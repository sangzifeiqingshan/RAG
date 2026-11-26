"""RAG 3.0 P4-3：用户反馈回流——把负反馈导出为候选评测样本。

数据源：
- `answer_likes`：点踩（is_liked=False）；
- `qa_events`：该用户最近的问题与通道；
- `messages`：该问题的助手回答原文。

导出 JSON：{question, answer, answer_from, created_at, feedback, review_status}
——**review_status 恒为 "pending"**：未经人工审核的反馈不得当作正确答案，
只有人工改写 expected_answer 后才能进评测集（由人工编辑导出文件完成）。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.conversation import Message


def export_negative_feedback(
    session: Session, *, user_id: int | None = None, limit: int = 100
) -> list[dict]:
    """导出点踩反馈及其问答原文；仅 pending 状态，需人工审核。"""
    # 负反馈存在 messages.feedback（-1 = 点踩）；AnswerLike 只存点赞
    query = select(Message).where(Message.feedback == -1).order_by(Message.created_at.desc())
    # Message 无 user_id 字段（会话级归属）；如需按用户过滤，由调用方先筛会话
    answers = session.scalars(query.limit(limit)).all()

    rows: list[dict] = []
    for answer_msg in answers:
        # 找同一会话里该回答之前最近的一条用户消息作为原始问题
        question_msg = session.scalar(
            select(Message)
            .where(
                Message.session_id == answer_msg.session_id,
                Message.role == "user",
                Message.created_at <= answer_msg.created_at,
            )
            .order_by(Message.created_at.desc())
        )
        rows.append(
            {
                "question": (question_msg.content if question_msg else "")[:500],
                "answer": (answer_msg.content or "")[:1000],
                "message_id": answer_msg.id,
                "session_id": answer_msg.session_id,
                "feedback": "dislike",
                "created_at": str(answer_msg.created_at),
                "review_status": "pending",
                "synthetic": False,
            }
        )
    return rows


def export_to_file(
    session: Session, out_path: str | Path, *, user_id: int | None = None, limit: int = 100
) -> dict:
    rows = export_negative_feedback(session, user_id=user_id, limit=limit)
    payload = {
        "exported_at": datetime.now().isoformat(timespec="seconds"),
        "review_note": "候选评测样本：必须人工审核并补充 expected_answer 后才可加入评测集",
        "rows": rows,
    }
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"exported": len(rows), "path": str(out)}
