"""A2A 统一派发服务：负责把合法信封交给下一个专家 Agent。"""

from __future__ import annotations

from typing import Any, Callable

from sqlalchemy.orm import Session

from app.agent.a2a import A2AEnvelope, decide_next_agent


HandoffHandler = Callable[[Session, A2AEnvelope, dict[str, Any]], dict[str, Any]]
NOTE_ARCHIVER_AGENT = "note_archiver"


class A2AHandoffService:
    """统一 A2A 接力入口，避免专家服务之间直接互调。"""

    _handlers: dict[str, HandoffHandler] = {}

    def __init__(self, db: Session):
        self.db = db

    @classmethod
    def register_handler(cls, agent_name: str, handler: HandoffHandler) -> None:
        """注册下游 Agent 处理器，后续接入新智能体时只扩展这里。"""
        cls._handlers[agent_name] = handler

    def dispatch(
        self,
        envelope_data: dict[str, Any] | None,
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """校验 A2A 信封并派发；目标 Agent 未接入时返回 pending。"""
        if not envelope_data:
            return self._result("skipped", None, "没有 A2A 信封")

        try:
            envelope = A2AEnvelope(**envelope_data)
        except Exception as exc:
            return self._result("blocked", None, f"A2A 信封格式非法: {exc}")

        next_agent = decide_next_agent(envelope)
        if not next_agent:
            status = "skipped" if not envelope.next_agent else "blocked"
            return self._result(status, envelope.next_agent, "未通过 A2A 调度校验")

        handler = self._handlers.get(next_agent)
        if handler is None:
            return self._result("pending", next_agent, "目标 Agent handler 尚未实现")

        try:
            data = handler(self.db, envelope, context or {})
        except Exception as exc:
            print(f"[A2A][note_archiver] 执行失败：next_agent={next_agent}, error={exc}")
            return self._result("failed", next_agent, f"目标 Agent 执行失败: {exc}")

        return self._result("dispatched", next_agent, "已派发下一个 Agent", data)

    @staticmethod
    def _result(
        status: str,
        next_agent: str | None,
        reason: str,
        data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        result: dict[str, Any] = {
            "status": status,
            "next_agent": next_agent,
            "reason": reason,
        }
        if data is not None:
            result["data"] = data
        return result


def _handle_note_archiver(
    db: Session,
    envelope: A2AEnvelope,
    context: dict[str, Any],
) -> dict[str, Any]:
    """执行笔记归档 Agent，生成内容后幂等保存。"""
    from app.services.note_archive_service import NoteArchiveService, NoteService

    user_id = context.get("user_id")
    if user_id is None:
        raise ValueError("缺少 user_id，无法生成学习笔记")

    state = context.get("state")
    if isinstance(state, dict) and state:
        print(f"[A2A][note_archiver] 开始归档：run_id={state.get('run_id')}, user_id={user_id}")
        archive = NoteArchiveService(db).archive_from_state(int(user_id), state)
        return NoteService(db).save_learning_quiz_note(
            user_id=int(user_id),
            session_id=int(state["session_id"]),
            source_run_id=str(state["run_id"]),
            archive=archive,
        )

    run_id = envelope.payload.get("run_id") if isinstance(envelope.payload, dict) else None
    if run_id:
        from app.services.workflow_run_service import WorkflowRunService

        print(f"[A2A][note_archiver] 通过 run_id 归档：run_id={run_id}, user_id={user_id}")
        run = WorkflowRunService.get_run_or_404(db, int(user_id), str(run_id))
        archive = NoteArchiveService(db).archive_from_run(int(user_id), run.run_id)
        return NoteService(db).save_learning_quiz_note(
            user_id=int(user_id),
            session_id=run.session_id,
            source_run_id=run.run_id,
            archive=archive,
        )

    raise ValueError("缺少学习测评 state，无法生成学习笔记")


A2AHandoffService.register_handler(NOTE_ARCHIVER_AGENT, _handle_note_archiver)
