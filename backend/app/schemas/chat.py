"""对话接口请求与响应模型。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ChatTurn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=8000)


class ChatFilters(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dept: list[str] | None = None
    doc_type: list[str] | None = None
    date_from: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    date_to: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=2000)
    kb_ids: list[str] = Field(min_length=1, max_length=8)
    history: list[ChatTurn] = Field(default_factory=list, max_length=40)
    temperature: float | None = Field(default=None, ge=0, le=2)
    top_p: float | None = Field(default=None, ge=0, le=1)
    max_tokens: int | None = Field(default=None, ge=64, le=8192)
    history_turns: int = Field(default=5, ge=0, le=20)
    filters: ChatFilters | None = None
    # 传入会话 ID 时，本轮问答会落库并在 done 事件里回传 message_id
    session_id: str | None = Field(default=None, max_length=64)
    # 覆盖检索模式，缺省取任务规格；知识库解析页可选稠密或混合
    retrieval_mode: Literal["dense", "hybrid"] | None = None
    # 覆盖生成模型，仅接受白名单内的值
    model: str | None = Field(default=None, max_length=64, pattern=r"^[a-zA-Z0-9._-]+$")
    # 知识库未命中时的兜底策略：refuse=拒答（默认，严格模式）；general=让大模型自由回答
    fallback: Literal["refuse", "general"] = "refuse"
    # 跳过语义缓存：既不读也不写。压测要压的是检索+生成，第二次请求就命中缓存
    # 等于什么都没测到；「重新生成」也用它强制走一遍完整链路。
    skip_cache: bool = False


class ChatMeta(BaseModel):
    intent: str
    rewritten_query: str
    context_count: int
    retrieval_ms: int
    degraded: list[str]
    refused: bool
    refuse_reason: str
