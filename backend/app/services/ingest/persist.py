"""解析产物落库（B8c）：IR → document_blocks / tables / images，外加版本状态。

设计：
- **按 (doc_id, version) 幂等**：同一版本重跑先删后插，不会重复堆积；
- **不删旧版本**：切版本只改 `document_parse_state.active_version`；
- **不改旧表**：`documents` / `document_chunks` 的写入仍由 `knowledge.py` 负责。

这一层只做"数据搬运 + 幂等"，不做解析/分块，便于单测（SQLite 也可跑）。
"""

from __future__ import annotations

import json

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models.kb import Document
from app.models.parsing import (
    DocumentBlockRow,
    DocumentImageRow,
    DocumentParseStateRow,
    DocumentTableRow,
)
from app.services.ingest.ir.schema import DocumentIR


def _bbox_json(block) -> str:  # noqa: ANN001
    box = block.bbox
    if box is None:
        return ""
    return json.dumps(
        {
            "x0": box.x0,
            "y0": box.y0,
            "x1": box.x1,
            "y1": box.y1,
            "page_width": box.page_width,
            "page_height": box.page_height,
        },
        ensure_ascii=False,
    )


def save_parse_artifacts(session: Session, ir: DocumentIR, version: int) -> dict[str, int]:
    """把一份 IR 的块/表格/图片写入；同版本重跑会先清空该版本数据。"""
    doc_id = ir.document_id

    session.execute(
        delete(DocumentBlockRow).where(
            DocumentBlockRow.doc_id == doc_id, DocumentBlockRow.version == version
        )
    )
    session.execute(
        delete(DocumentTableRow).where(
            DocumentTableRow.doc_id == doc_id, DocumentTableRow.version == version
        )
    )
    session.execute(
        delete(DocumentImageRow).where(
            DocumentImageRow.doc_id == doc_id, DocumentImageRow.version == version
        )
    )

    blocks = 0
    for block in ir.blocks:
        session.add(
            DocumentBlockRow(
                block_id=block.block_id,
                doc_id=doc_id,
                version=version,
                page_no=block.page_no,
                block_type=block.block_type,
                section_path=" > ".join(block.section_path)[:512],
                bbox_json=_bbox_json(block),
                reading_order=block.reading_order,
                status=block.extraction_status,
                confidence=block.confidence,
            )
        )
        blocks += 1

    tables = 0
    images = 0
    for block in ir.blocks:
        table = block.table
        if table is not None:
            session.add(
                DocumentTableRow(
                    table_id=table.table_id,
                    doc_id=doc_id,
                    version=version,
                    page_no=table.page_no if table.page_no is not None else block.page_no,
                    caption=(table.caption or "")[:512],
                    headers_json=json.dumps(table.headers, ensure_ascii=False),
                    rows_json=json.dumps(table.rows, ensure_ascii=False),
                    merged_json=json.dumps(table.merged_cells, ensure_ascii=False),
                    continuation_id=table.continuation_id,
                    structure_confidence=table.structure_confidence,
                )
            )
            tables += 1

        image = block.image
        if image is not None:
            session.add(
                DocumentImageRow(
                    image_id=image.image_id,
                    doc_id=doc_id,
                    version=version,
                    page_no=image.page_no if image.page_no is not None else block.page_no,
                    image_path=image.image_path,
                    image_hash=image.image_hash,
                    ocr_text=image.ocr_text,
                    ocr_confidence=image.ocr_confidence,
                    vision_description=image.vision_description,
                    vision_model=image.vision_model,
                    is_decorative=1 if image.is_decorative else 0,
                    status=image.extraction_status,
                )
            )
            images += 1

    session.flush()
    return {"blocks": blocks, "tables": tables, "images": images}


def activate_version(
    session: Session,
    doc_id: str,
    version: int,
    *,
    parser_name: str = "",
    parser_version: str = "",
    chunk_strategy_version: str = "v1",
) -> DocumentParseStateRow:
    """切换 active_version（只改状态，不删旧数据）。"""
    state = session.get(DocumentParseStateRow, doc_id)
    if state is None:
        state = DocumentParseStateRow(doc_id=doc_id, active_version=version)
        session.add(state)
    state.active_version = version
    state.parser_name = parser_name or state.parser_name
    state.parser_version = parser_version or state.parser_version
    state.chunk_strategy_version = chunk_strategy_version or state.chunk_strategy_version
    session.flush()
    return state


def load_active_version(session: Session, doc_id: str) -> int | None:
    state = session.get(DocumentParseStateRow, doc_id)
    return state.active_version if state is not None else None


def load_artifacts(session: Session, doc_id: str, version: int | None = None) -> dict:
    """读取某版本的块/表格/图片（version 为空时取 active_version）。"""
    target = version if version is not None else load_active_version(session, doc_id)
    if target is None:
        return {"version": None, "blocks": [], "tables": [], "images": []}

    blocks = session.scalars(
        select(DocumentBlockRow)
        .where(DocumentBlockRow.doc_id == doc_id, DocumentBlockRow.version == target)
        .order_by(DocumentBlockRow.page_no, DocumentBlockRow.reading_order)
    ).all()
    tables = session.scalars(
        select(DocumentTableRow).where(
            DocumentTableRow.doc_id == doc_id, DocumentTableRow.version == target
        )
    ).all()
    images = session.scalars(
        select(DocumentImageRow).where(
            DocumentImageRow.doc_id == doc_id, DocumentImageRow.version == target
        )
    ).all()

    return {
        "version": target,
        "blocks": [
            {
                "block_id": row.block_id,
                "block_type": row.block_type,
                "page_no": row.page_no,
                "section_path": [part for part in row.section_path.split(" > ") if part],
                "reading_order": row.reading_order,
                "status": row.status,
                "bbox": json.loads(row.bbox_json) if row.bbox_json else None,
            }
            for row in blocks
        ],
        "tables": [
            {
                "table_id": row.table_id,
                "page_no": row.page_no,
                "caption": row.caption,
                "headers": json.loads(row.headers_json),
                "rows": json.loads(row.rows_json),
                "merged_cells": json.loads(row.merged_json),
                "structure_confidence": row.structure_confidence,
            }
            for row in tables
        ],
        "images": [
            {
                "image_id": row.image_id,
                "page_no": row.page_no,
                "image_path": row.image_path,
                "image_hash": row.image_hash,
                "ocr_text": row.ocr_text,
                "ocr_confidence": row.ocr_confidence,
                "vision_description": row.vision_description,
                "vision_model": row.vision_model,
                "is_decorative": bool(row.is_decorative),
                "status": row.status,
            }
            for row in images
        ],
    }


def active_versions_for_kbs(
    session: Session, kb_ids: list[str], *, default_version: int = 1
) -> dict[str, int]:
    """知识库内每份文档的 active_version；无状态行的（legacy）文档按 default 兜底。

    这保证"接入版本机制前"已入库的文档不会被版本过滤排除。
    """
    if not kb_ids:
        return {}
    rows = session.execute(
        select(Document.doc_id, DocumentParseStateRow.active_version)
        .join(DocumentParseStateRow, Document.doc_id == DocumentParseStateRow.doc_id)
        .where(Document.kb_id.in_(kb_ids))
    ).all()
    versions = {doc_id: int(active or default_version) for doc_id, active in rows}

    # 没有 parse_state 的文档补默认版本，避免被过滤掉
    missing = session.scalars(
        select(Document.doc_id).where(
            Document.kb_id.in_(kb_ids), ~Document.doc_id.in_(versions.keys())
        )
    ).all()
    for doc_id in missing:
        versions[doc_id] = default_version
    return versions


def purge_parse_artifacts(session: Session, doc_id: str) -> int:
    """删除文档的全部解析产物（4 表）；删除文档时调用。"""
    deleted = 0
    for model in (
        DocumentBlockRow,
        DocumentTableRow,
        DocumentImageRow,
        DocumentParseStateRow,
    ):
        result = session.execute(delete(model).where(model.doc_id == doc_id))
        deleted += int(result.rowcount or 0)
    return deleted


def rollback_version(session: Session, doc_id: str, version: int) -> bool:
    """把 active_version 切回历史版本。

    校验：目标版本必须存在结构数据（document_blocks 有行），否则拒绝——
    回滚到一个"没有块"的版本等于把文档变空。
    """
    exists = session.scalar(
        select(func.count())
        .select_from(DocumentBlockRow)
        .where(DocumentBlockRow.doc_id == doc_id, DocumentBlockRow.version == version)
    )
    if not exists:
        return False

    state = session.get(DocumentParseStateRow, doc_id)
    if state is None:
        return False
    state.active_version = version
    session.flush()
    return True
