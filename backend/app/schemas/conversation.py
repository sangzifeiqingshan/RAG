"""对话会话与反馈的请求/响应模型。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class SessionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(default="新对话", max_length=32)
    kb_ids: list[str] = Field(default_factory=list, max_length=8)
    model: str = Field(default="qwen-max", max_length=64)
    temperature: float = Field(default=0.2, ge=0, le=2)
    top_p: float = Field(default=0.8, ge=0, le=1)
    max_tokens: int = Field(default=2048, ge=64, le=8192)
    history_turns: int = Field(default=5, ge=0, le=20)


class SessionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=32)
    kb_ids: list[str] | None = Field(default=None, max_length=8)
    model: str | None = Field(default=None, max_length=64)
    temperature: float | None = Field(default=None, ge=0, le=2)
    top_p: float | None = Field(default=None, ge=0, le=1)
    max_tokens: int | None = Field(default=None, ge=64, le=8192)
    history_turns: int | None = Field(default=None, ge=0, le=20)


class SessionOut(BaseModel):
    session_id: str
    title: str
    kb_ids: list[str]
    model: str
    temperature: float
    top_p: float
    max_tokens: int
    history_turns: int
    message_count: int
    updated_at: str


class MessageOut(BaseModel):
    id: int
    role: str
    content: str
    citations: list[dict]
    coverage: float
    unsourced: bool
    elapsed_ms: int
    feedback: int
    feedback_note: str
    created_at: str


class FeedbackIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: Literal[-1, 0, 1]
    note: str = Field(default="", max_length=200)
