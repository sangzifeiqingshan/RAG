"""「我的点赞」接口：查询与取消。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, status

from app.core.deps import CurrentUser, DbSession
from app.models.conversation import Message
from app.schemas.like import LikeListOut, LikeOut
from app.services import likes as like_service

router = APIRouter(prefix="/api/v1/likes", tags=["点赞"])


@router.get("", response_model=LikeListOut, summary="我的点赞列表")
def list_likes(
    db: DbSession,
    user: CurrentUser,
    keyword: str = Query(default="", max_length=64, description="按问题或回答正文模糊搜索"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> LikeListOut:
    keyword = keyword.strip()
    rows = like_service.list_likes(db, user.id, keyword, limit, offset)
    items = [
        LikeOut(
            id=like.id,
            message_id=like.message_id,
            session_id=like.session_id,
            session_title=title,
            question=like.question,
            answer=like.answer,
            note=like.note,
            created_at=like.created_at.strftime("%Y-%m-%d %H:%M:%S"),
        )
        for like, title in rows
    ]
    return LikeListOut(total=like_service.count_likes(db, user.id, keyword), items=items)


@router.delete("/{like_id}", status_code=status.HTTP_204_NO_CONTENT, summary="取消点赞")
def delete_like(like_id: int, db: DbSession, user: CurrentUser) -> None:
    like = like_service.get_like(db, like_id)
    if like is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="点赞记录不存在")
    if like.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="无权删除该点赞记录")

    # 同步把消息上的评价标记清掉，避免对话页仍显示已点赞
    message = db.get(Message, like.message_id)
    if message is not None:
        message.feedback = 0
        message.feedback_note = ""
    db.delete(like)
    db.commit()
