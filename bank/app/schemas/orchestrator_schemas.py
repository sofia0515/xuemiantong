"""流程总控接口模型。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class AgentTaskStartRequest(BaseModel):
    """流程总控启动请求。"""

    session_id: int = Field(gt=0, description="会话ID")
    session_model: int = Field(default=0, ge=0, le=2, description="会话模式：0学习 1面试 2笔记")
    request_text: str = Field(min_length=1, max_length=8000, description="用户输入")
    agent_name: str | None = Field(default=None, max_length=64, description="前端选择的智能体名称")
    select_model: int = Field(default=0, ge=0, le=5, description="模型选择标记")
    question_count: int | None = Field(default=5, ge=1, description="题目数量，默认5题")
    provider: str = Field(default="deepseek", max_length=32, description="模型供应商")


class AgentTaskStartResponse(BaseModel):
    """流程总控启动响应。"""

    route_type: str = Field(description="路由类型：workflow/chat")
    target_agent: str | None = Field(default=None, description="实际命中的智能体")
    workflow_type: str | None = Field(default=None, description="工作流类型")
    run_id: str | None = Field(default=None, description="工作流运行ID")
    status: str = Field(description="当前状态")
    data: dict[str, Any] = Field(default_factory=dict, description="业务数据")
