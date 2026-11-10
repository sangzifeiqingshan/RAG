"""点赞记录服务：与消息反馈联动，并提供「我的点赞」查询。"""

from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.conversation import Conversation, Message
from app.models.like import AnswerLike


def _preceding_question(db: Session, message: Message) -> str:
    """取同会话中该回答之前最近的一条用户提问。"""
    row = db.scalar(
        select(Message)
        .where(
            Message.session_id == message.session_id,
            Message.role == "user",
            Message.id < message.id,
        )
        .order_by(Message.id.desc())
        .limit(1)
    )
    return row.content if row is not None else ""


def upsert_like(db: Session, user_id: int, message: Message, note: str = "") -> AnswerLike:
    """写入或刷新一条点赞记录。重复点赞只更新时间与备注，不产生新行。"""
    row = db.scalar(
        select(AnswerLike).where(AnswerLike.user_id == user_id, AnswerLike.message_id == message.id)
    )
    question = _preceding_question(db, message)
    if row is None:
        row = AnswerLike(
            user_id=user_id,
            message_id=message.id,
            session_id=message.session_id,
            question=question,
            answer=message.content,
            note=note,
        )
        db.add(row)
    else:
        # 回答可能被重新生成过，点赞时以当前正文为准
        row.question = question
        row.answer = message.content
        row.note = note
    db.flush()
    return row


def remove_like(db: Session, user_id: int, message_id: int) -> bool:
    """取消点赞。返回是否确实删掉了记录。"""
    row = db.scalar(
        select(AnswerLike).where(AnswerLike.user_id == user_id, AnswerLike.message_id == message_id)
    )
    if row is None:
        return False
    db.delete(row)
    db.flush()
    return True


def _keyword_filter(keyword: str):
    pattern = f"%{keyword}%"
    return or_(AnswerLike.question.like(pattern), AnswerLike.answer.like(pattern))


def count_likes(db: Session, user_id: int, keyword: str = "") -> int:
    stmt = select(func.count()).select_from(AnswerLike).where(AnswerLike.user_id == user_id)
    if keyword:
        stmt = stmt.where(_keyword_filter(keyword))
    return int(db.scalar(stmt) or 0)


def list_likes(
    db: Session, user_id: int, keyword: str = "", limit: int = 20, offset: int = 0
) -> list[tuple[AnswerLike, str]]:
    """按时间倒序返回 (点赞记录, 会话标题)。会话已删除时标题为空串。"""
    stmt = (
        select(AnswerLike, Conversation.title)
        .outerjoin(Conversation, Conversation.session_id == AnswerLike.session_id)
        .where(AnswerLike.user_id == user_id)
        .order_by(AnswerLike.created_at.desc(), AnswerLike.id.desc())
        .limit(limit)
        .offset(offset)
    )
    if keyword:
        stmt = stmt.where(_keyword_filter(keyword))
    return [(row, title or "") for row, title in db.execute(stmt).all()]


def get_like(db: Session, like_id: int) -> AnswerLike | None:
    return db.get(AnswerLike, like_id)
