"""轻量流程总控服务：根据前端智能体名称和关键词或语义意图选择工作流或通用聊天。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Union

from fastapi import BackgroundTasks
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.core import raise_error
from app.db import SessionLocal
from app.services.a2a_handoff_service import A2AHandoffService
from app.services.learning_workflow_service import LEARNING_WORKFLOW_TYPE, LearningWorkflowService
from app.services.prompt_template_service import AGENT_CONFIG
from app.services.stream_chat_service import StreamChatService
from app.utils.intent_classifier import classify_intent

CHAT_ROUTE_TYPE = "chat"
WORKFLOW_ROUTE_TYPE = "workflow"
QUIZ_AGENT = "quiz_generate_workflow"

@dataclass(frozen=True)
class WorkflowRouteRule:
    """工作流路由规则：先关键词快筛，再语义兜底。"""

    workflow_type: str
    required_keywords: tuple[str, ...]
    intent_examples: tuple[str, ...]
    threshold: float = 0.5

WORKFLOW_ROUTE_RULES: dict[str, WorkflowRouteRule] = {
    QUIZ_AGENT: WorkflowRouteRule(
        workflow_type=LEARNING_WORKFLOW_TYPE,
        required_keywords=("题", "题目", "出题", "刷题", "练习", "测验", "测评", "小测", "面试题"),
        intent_examples=(
            "帮我生成一套学习测评",
            "我想做个测试",
            "来个随堂小考",
            "检测一下我对这个知识点的掌握情况",
        ),
    ),
}

class OrchestratorService:
    """流程总控：只负责路由选择和启动对应服务，不承载具体业务节点。"""

    def __init__(self, db: Session):
        self.db = db

    def start_task(
        self,
        *,
        user_id: int,
        session_id: int,
        request_text: str,
        select_model: str,
        session_model: int = 0,
        agent_name: str | None = None,
        question_count: int | None = None,
        provider: str = "deepseek",
    ) -> Union[dict[str, Any], StreamingResponse]:
        """根据路由结果启动工作流，未命中时直接调用流式聊天服务。"""
        print("\n" + "="*80)
        print(f"[Orchestrator] 收到任务请求: agent_name='{agent_name}', session_id={session_id}")
        print(f"[Orchestrator] 用户输入: {request_text[:100]}...")

        clean_text = request_text.strip()
        clean_agent_name = agent_name.strip() if agent_name else None

        # 路由选择:关键词快筛优先，语义识别作为兜底
        route = self.route(clean_agent_name, clean_text)

        if route.get("workflow_type") == LEARNING_WORKFLOW_TYPE:
            print(f"[Orchestrator] 路由决策: {route.get('route_type')} -> {route.get('workflow_type')}")
            print(f"[Orchestrator] 决策原因: {route.get('reason')}")
            state = LearningWorkflowService(self.db).start(
                user_id=user_id,
                session_id=session_id,
                request_text=clean_text,
                question_count=question_count,
                provider=provider,
            )
            return {
                "route_type": WORKFLOW_ROUTE_TYPE,
                "target_agent": QUIZ_AGENT,
                "workflow_type": LEARNING_WORKFLOW_TYPE,
                "run_id": state["run_id"],
                "status": state["status"],
                "data": {"quiz": state["quiz"]},
            }

        chat_scene = AGENT_CONFIG[clean_agent_name]["scene"] if clean_agent_name else None
        print("[Orchestrator] 未命中工作流，直接调用 StreamChatService.stream_chat")
        return StreamChatService.stream_chat(
            db=self.db,
            user_id=user_id,
            session_id=session_id,
            session_model=session_model,
            request_text=request_text,
            select_model=select_model,
            provider=provider,
            agent_name=clean_agent_name,
            scene=chat_scene,
        )

    def route(self, agent_name: str | None, request_text: str) -> dict[str, str | None]:
        """混合路由：关键词快筛优先，语义识别作为兜底。"""
        if not agent_name:
            return {"route_type": CHAT_ROUTE_TYPE, "workflow_type": None, "reason": "未指定智能体，使用通用聊天"}

        if agent_name not in AGENT_CONFIG:
            raise_error(code=400, message="未知智能体", detail={"agent_name": agent_name})

        rule = WORKFLOW_ROUTE_RULES.get(agent_name)
        if not rule:
            return {"route_type": CHAT_ROUTE_TYPE, "workflow_type": None, "reason": "该智能体未配置工作流"}

        #关键词快筛
        if self._keyword_hit(request_text, rule.required_keywords):
            return {"route_type": WORKFLOW_ROUTE_TYPE, "workflow_type": rule.workflow_type, "reason": "关键词快筛命中"}

        #语义确认
        intent_match = classify_intent(
            text=request_text,
            examples={rule.workflow_type: rule.intent_examples},
            threshold=rule.threshold,
            default_label=CHAT_ROUTE_TYPE,
        )
        if intent_match.label == rule.workflow_type:
            return {"route_type": WORKFLOW_ROUTE_TYPE, "workflow_type": rule.workflow_type, "reason": f"语义确认命中(score: {intent_match.score:.2f})"}

        return {"route_type": CHAT_ROUTE_TYPE, "workflow_type": None, "reason": "关键词和语义均未命中"}

    @staticmethod
    def _keyword_hit(text: str, keywords: tuple[str, ...]) -> bool:
        """宽松关键词快筛，明确出题意图无需加载语义模型。"""
        return any(keyword in text for keyword in keywords)


    def dispatch_a2a_handoff(
        self,
        state: dict[str, Any],
        user_id: int,
        background_tasks: BackgroundTasks | None = None,
    ) -> dict[str, Any]:
        """统一触发 A2A 接力派发；可选后台执行，避免接口同步等待下游 Agent。"""
        if background_tasks is None:
            return A2AHandoffService(self.db).dispatch(
                state.get("a2a_envelope"),
                context={"state": state, "user_id": user_id},
            )

        envelope = state.get("a2a_envelope") if isinstance(state, dict) else None
        if not isinstance(envelope, dict) or not envelope.get("next_agent"):
            return {"status": "skipped", "next_agent": None, "reason": "没有需要接力的下游 Agent"}

        background_tasks.add_task(self._dispatch_a2a_handoff_task, state, user_id)
        return {"status": "pending", "next_agent": envelope.get("next_agent"), "reason": "A2A 接力已提交后台执行"}

    @staticmethod
    def _dispatch_a2a_handoff_task(state: dict[str, Any], user_id: int) -> None:
        db = SessionLocal()
        try:
            result = OrchestratorService(db).dispatch_a2a_handoff(state, user_id)
            print(f"[Orchestrator][A2A] 后台接力结束：run_id={state.get('run_id')}, next_agent={result.get('next_agent')}, status={result.get('status')}")
        except Exception as exc:
            print(f"[Orchestrator][A2A] 后台接力异常：run_id={state.get('run_id')}, error={exc}")
        finally:
            db.close()
    