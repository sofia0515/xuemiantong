"""学习工作流接口模型。"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class LearningWorkflowStartRequest(BaseModel):
    """启动学习测评请求。"""

    session_id: int = Field(gt=0, description="学习会话ID")
    request_text: str = Field(min_length=1, max_length=2000, description="用户出题要求")
    question_count: int | None = Field(default=5, ge=1, description="题目数量，默认5题")
    provider: str = Field(default="deepseek", max_length=32, description="模型供应商")


class LearningAnswerItem(BaseModel):
    """单题答案。"""

    question_id: str = Field(min_length=1, max_length=64)
    value: Any


class LearningWorkflowSubmitRequest(BaseModel):
    """提交学习测评答案请求。"""

    answers: list[LearningAnswerItem] = Field(min_length=1, description="整套题答案")


class LearningWorkflowStartResponse(BaseModel):
    """启动学习测评响应。"""

    run_id: str
    status: str
    quiz: dict[str, Any]


class LearningWorkflowSubmitResponse(BaseModel):
    """提交学习测评响应。"""

    run_id: str
    status: str
    score: int
    evaluation: dict[str, Any]
    weaknesses: list[str]
    review: str
    next_agent: str | None = Field(default=None, description="A2A 调度器建议的下一个专家 Agent")
    handoff_result: dict[str, Any] = Field(default_factory=dict, description="A2A 统一派发结果")


class LearningWorkflowDetailResponse(BaseModel):
    """学习工作流详情响应。"""

    run_id: str
    status: str
    state: dict[str, Any]
