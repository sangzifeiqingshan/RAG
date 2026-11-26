"""父块落库：parent 全文存 MySQL，供 small-to-big 回填与段落级引用。"""

from __future__ import annotations

from sqlalchemy import delete

from app.core.db import SessionLocal
from app.models.document import ParentChunk
from app.schemas.document import Chunk


def save_parents(
    doc_id: str,
    kb_id: str,
    parents: list[Chunk],
    tenant_id: str = "t1",
    dept: str = "edu",
    level: str = "internal",
    version: int = 1,
) -> int:
    """整篇覆盖写入父块。父块不参与向量检索，全量重写成本可忽略。"""
    with SessionLocal() as session:
        session.execute(delete(ParentChunk).where(ParentChunk.doc_id == doc_id))
        session.add_all(
            [
                ParentChunk(
                    parent_id=chunk.chunk_id,
                    doc_id=doc_id,
                    kb_id=kb_id,
                    text=chunk.text,
                    page_no=chunk.page_no,
                    char_start=chunk.char_start,
                    char_end=chunk.char_end,
                    token_count=chunk.token_count,
                    tenant_id=tenant_id,
                    dept=dept,
                    level=level,
                    version=version,
                )
                for chunk in parents
            ]
        )
        session.commit()
    return len(parents)


def save_parents_versioned(
    doc_id: str,
    kb_id: str,
    parents: list[Chunk],
    *,
    tenant_id: str = "t1",
    dept: str = "edu",
    level: str = "internal",
    version: int = 1,
    session=None,  # noqa: ANN001 - 传入外部会话时复用同一事务
) -> int:
    """按版本写父块：只清理**同版本**旧数据，不影响历史版本。

    与 `save_parents` 的区别：后者会删除该 doc 的全部父块，多版本共存时会把
    旧版本的父块一起删掉，导致旧版本引用回填失效。
    """
    from sqlalchemy.orm import Session

    own = session is None
    target = SessionLocal() if own else session
    try:
        target.execute(
            delete(ParentChunk).where(
                ParentChunk.doc_id == doc_id, ParentChunk.version == version
            )
        )
        target.add_all(
            [
                ParentChunk(
                    parent_id=chunk.chunk_id,
                    doc_id=doc_id,
                    kb_id=kb_id,
                    text=chunk.text,
                    page_no=chunk.page_no,
                    char_start=chunk.char_start,
                    char_end=chunk.char_end,
                    token_count=chunk.token_count,
                    tenant_id=tenant_id,
                    dept=dept,
                    level=level,
                    version=version,
                )
                for chunk in parents
            ]
        )
        if own and isinstance(target, Session):
            target.commit()
        else:
            target.flush()
    finally:
        if own:
            target.close()
    return len(parents)


def load_parents(parent_ids: list[str]) -> dict[str, ParentChunk]:
    if not parent_ids:
        return {}
    with SessionLocal() as session:
        rows = session.query(ParentChunk).filter(ParentChunk.parent_id.in_(parent_ids)).all()
        return {row.parent_id: row for row in rows}
