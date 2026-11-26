"""文档结构预览接口（v2）：结构树 / 表格 / 图片。

数据来源是 `document_blocks` / `document_tables` / `document_images`（按版本），
默认读 `active_version`；也允许显式指定 `version` 做新旧对比。

权限：复用 `knowledge.get_document`（按 owner 校验），越权统一返回 404，
不泄露"文档存在但你没权限"这一信息。
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, status

from app.core.deps import CurrentUser, DbSession
from app.services import knowledge
from app.services.ingest.persist import (
    load_active_version,
    load_artifacts,
    rollback_version,
)
from app.services.knowledge import KnowledgeError

router = APIRouter(prefix="/api/v1", tags=["文档结构"])


def _doc_or_404(db, doc_id: str, user):  # noqa: ANN001, ANN202
    try:
        return knowledge.get_document(db, doc_id, user.id)
    except KnowledgeError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@router.get("/documents/{doc_id}/structure", summary="文档结构预览（块/表格/图片）")
def get_structure(
    doc_id: str,
    db: DbSession,
    user: CurrentUser,
    version: int | None = Query(default=None, ge=1, description="不传则读 active_version"),
) -> dict:
    doc = _doc_or_404(db, doc_id, user)
    payload = load_artifacts(db, doc_id, version)
    active = load_active_version(db, doc_id)

    return {
        "doc_id": doc.doc_id,
        "filename": doc.filename,
        "doc_type": doc.doc_type,
        "page_count": doc.page_count,
        "version": payload["version"],
        "active_version": active,
        "counts": {
            "blocks": len(payload["blocks"]),
            "tables": len(payload["tables"]),
            "images": len(payload["images"]),
        },
        "blocks": payload["blocks"],
        "tables": payload["tables"],
        "images": payload["images"],
    }


@router.get("/documents/{doc_id}/tables/{table_id}", summary="单个表格结构")
def get_table(
    doc_id: str,
    table_id: str,
    db: DbSession,
    user: CurrentUser,
    version: int | None = Query(default=None, ge=1),
) -> dict:
    _doc_or_404(db, doc_id, user)
    payload = load_artifacts(db, doc_id, version)
    for table in payload["tables"]:
        if table["table_id"] == table_id:
            return {"doc_id": doc_id, "version": payload["version"], **table}
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="表格不存在")


@router.get("/documents/{doc_id}/images/{image_id}", summary="单张图片元数据")
def get_image(
    doc_id: str,
    image_id: str,
    db: DbSession,
    user: CurrentUser,
    version: int | None = Query(default=None, ge=1),
) -> dict:
    _doc_or_404(db, doc_id, user)
    payload = load_artifacts(db, doc_id, version)
    for image in payload["images"]:
        if image["image_id"] == image_id:
            return {"doc_id": doc_id, "version": payload["version"], **image}
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="图片不存在")


@router.post(
    "/documents/{doc_id}/rollback",
    summary="回滚到历史解析版本（owner 校验）",
)
def rollback_to_version(
    doc_id: str,
    db: DbSession,
    user: CurrentUser,
    version: int = Query(..., ge=1, description="目标历史版本"),
) -> dict:
    doc = _doc_or_404(db, doc_id, user)
    current = load_active_version(db, doc_id)
    if version == current:
        return {"doc_id": doc_id, "active_version": current, "changed": False}

    if not rollback_version(db, doc_id, version):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="目标版本不存在")
    db.commit()
    return {
        "doc_id": doc_id,
        "active_version": version,
        "previous_version": current,
        "changed": True,
    }
