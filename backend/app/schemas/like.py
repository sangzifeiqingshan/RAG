"""点赞记录的响应模型。"""

from __future__ import annotations

from pydantic import BaseModel


class LikeOut(BaseModel):
    id: int
    message_id: int
    session_id: str
    session_title: str
    question: str
    answer: str
    note: str
    created_at: str


class LikeListOut(BaseModel):
    total: int
    items: list[LikeOut]
