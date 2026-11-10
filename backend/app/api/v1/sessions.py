"""对话会话、消息历史与反馈接口。"""

from __future__ import annotations

import json
import uuid

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from app.core.deps import CurrentUser, DbSession
from app.models.conversation import Conversation, Message
from app.schemas.conversation import (
    FeedbackIn,
    MessageOut,
    SessionCreate,
    SessionOut,
    SessionUpdate,
)
from app.services import likes as like_service

router = APIRouter(prefix="/api/v1", tags=["会话"])


def _split_kb_ids(raw: str) -> list[str]:
    return [item for item in raw.split(",") if item]


def _session_out(row: Conversation) -> SessionOut:
    return SessionOut(
        session_id=row.session_id,
        title=row.title,
        kb_ids=_split_kb_ids(row.kb_ids),
        model=row.model,
        temperature=row.temperature,
        top_p=row.top_p,
        max_tokens=row.max_tokens,
        history_turns=row.history_turns,
        message_count=row.message_count,
        updated_at=row.updated_at.strftime("%Y-%m-%d %H:%M:%S"),
    )


def _message_out(row: Message) -> MessageOut:
    try:
        citations = json.loads(row.citations)
    except json.JSONDecodeError:
        citations = []
    return MessageOut(
        id=row.id,
        role=row.role,
        content=row.content,
        citations=citations,
        coverage=row.coverage,
        unsourced=row.unsourced,
        elapsed_ms=row.elapsed_ms,
        feedback=row.feedback,
        feedback_note=row.feedback_note,
        created_at=row.created_at.strftime("%Y-%m-%d %H:%M:%S"),
    )


def _get_session(db, session_id: str, user_id: int) -> Conversation:
    row = db.scalar(
        select(Conversation).where(
            Conversation.session_id == session_id, Conversation.user_id == user_id
        )
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="会话不存在或无权访问")
    return row


@router.get("/sessions", response_model=list[SessionOut], summary="会话列表")
def list_sessions(db: DbSession, user: CurrentUser) -> list[SessionOut]:
    rows = db.scalars(
        select(Conversation)
        .where(Conversation.user_id == user.id)
        .order_by(Conversation.updated_at.desc())
    )
    return [_session_out(row) for row in rows]


@router.post(
    "/sessions",
    response_model=SessionOut,
    status_code=status.HTTP_201_CREATED,
    summary="新建会话",
)
def create_session(payload: SessionCreate, db: DbSession, user: CurrentUser) -> SessionOut:
    row = Conversation(
        session_id=f"cs_{uuid.uuid4().hex[:12]}",
        user_id=user.id,
        title=payload.title.strip() or "新对话",
        kb_ids=",".join(payload.kb_ids),
        model=payload.model,
        temperature=payload.temperature,
        top_p=payload.top_p,
        max_tokens=payload.max_tokens,
        history_turns=payload.history_turns,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _session_out(row)


@router.patch("/sessions/{session_id}", response_model=SessionOut, summary="重命名或改参数")
def update_session(
    session_id: str, payload: SessionUpdate, db: DbSession, user: CurrentUser
) -> SessionOut:
    row = _get_session(db, session_id, user.id)
    if payload.title is not None:
        row.title = payload.title.strip() or row.title
    if payload.kb_ids is not None:
        row.kb_ids = ",".join(payload.kb_ids)
    if payload.model is not None:
        row.model = payload.model
    if payload.temperature is not None:
        row.temperature = payload.temperature
    if payload.top_p is not None:
        row.top_p = payload.top_p
    if payload.max_tokens is not None:
        row.max_tokens = payload.max_tokens
    if payload.history_turns is not None:
        row.history_turns = payload.history_turns
    db.commit()
    db.refresh(row)
    return _session_out(row)


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT, summary="删除会话")
def delete_session(session_id: str, db: DbSession, user: CurrentUser) -> None:
    row = _get_session(db, session_id, user.id)
    db.delete(row)
    db.commit()


@router.get(
    "/sessions/{session_id}/messages",
    response_model=list[MessageOut],
    summary="会话消息历史",
)
def list_messages(session_id: str, db: DbSession, user: CurrentUser) -> list[MessageOut]:
    _get_session(db, session_id, user.id)
    rows = db.scalars(
        select(Message)
        .where(Message.session_id == session_id)
        .order_by(Message.created_at, Message.id)
    )
    return [_message_out(row) for row in rows]


@router.post("/messages/{message_id}/feedback", response_model=MessageOut, summary="点赞点踩")
def submit_feedback(
    message_id: int, payload: FeedbackIn, db: DbSession, user: CurrentUser
) -> MessageOut:
    row = db.get(Message, message_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="消息不存在")

    owner = db.scalar(
        select(Conversation).where(
            Conversation.session_id == row.session_id, Conversation.user_id == user.id
        )
    )
    if owner is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权评价该消息")

    row.feedback = payload.value
    row.feedback_note = payload.note

    # 点赞沉淀到独立表，便于用户日后回看；取消点赞（含改为点踩）时删除记录
    if payload.value == 1:
        like_service.upsert_like(db, user.id, row, payload.note)
    else:
        like_service.remove_like(db, user.id, row.id)

    db.commit()
    db.refresh(row)
    return _message_out(row)
