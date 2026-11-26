"""带落库的入库编排（B8c 收尾）：流水线 + 解析产物落库 + 版本激活。

与 `pipeline.run_ingest` 的分工：
- `run_ingest`：只算（解析→分块→向量→写向量库），返回结果；
- `ingest_and_persist`：在"结果确认写入成功"之后，落 MySQL 结构表与 IR 文件，并切 active_version。

**只有在 `result.ok` 时才落库与激活**：写少了几条向量却把版本切过去，
用户就会搜到"半个文档"——这是比直接失败更糟的状态。
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models.kb import DocumentChunk
from app.services.ingest.incremental import content_hash
from app.services.ingest.ir_store import IRStore
from app.services.ingest.parser_registry import ENGINE_LAYOUT
from app.services.ingest.persist import (
    activate_version,
    load_active_version,
    save_parse_artifacts,
)
from app.services.ingest.pipeline import (
    ChunkParams,
    Embedder,
    IndexerLike,
    IngestResult,
    StructuredChunk,
    run_ingest,
)


def mirror_child_chunks(
    session: Session, doc_id: str, kb_id: str, chunks: list[StructuredChunk]
) -> int:
    """把 child 块镜像进 `document_chunks`（Milvus 的关系库镜像）。

    规则与既有实现保持一致：
    - 只镜像 child（parent 在 `parent_chunks`）；
    - 先清掉该文档**未删除**的旧镜像，再按当前切块重写；
    - 墓碑（deleted=True）的 content_hash 不再写回，避免"删过的块复活"。
    """
    tombstones = {
        row
        for row in session.scalars(
            select(DocumentChunk.content_hash).where(
                DocumentChunk.doc_id == doc_id, DocumentChunk.deleted.is_(True)
            )
        ).all()
        if row
    }

    session.execute(
        delete(DocumentChunk).where(
            DocumentChunk.doc_id == doc_id, DocumentChunk.deleted.is_(False)
        )
    )

    written = 0
    for ordinal, chunk in enumerate([item for item in chunks if item.chunk_type == "child"]):
        digest = content_hash(chunk.text)
        if digest in tombstones:
            continue
        session.add(
            DocumentChunk(
                chunk_id=chunk.chunk_id,
                doc_id=doc_id,
                kb_id=kb_id,
                parent_id=chunk.parent_id or "",
                ordinal=ordinal,
                text=chunk.text,
                page_no=chunk.page_no or 1,
                char_start=chunk.char_start,
                char_end=chunk.char_end,
                token_count=chunk.token_count,
                content_hash=digest,
            )
        )
        written += 1
    session.flush()
    return written


def retire_older_versions(
    indexer: IndexerLike, doc_id: str, keep_version: int, *, dry_run: bool = False
) -> int:
    """清理旧版本的向量（延迟清理用）。

    为什么放在"切换成功之后"单独一步：
    - 保留旧版本才能做新旧对照与回滚；
    - 但旧向量留在 Milvus 里会被检索命中，所以清理不能忘。
    返回被删除条数；indexer 不支持该操作时返回 0 且不报错。
    """
    if dry_run:
        return 0
    remover = getattr(indexer, "delete_older_versions", None)
    if remover is None:
        return 0
    deleted = remover(doc_id, keep_version)
    return int(deleted or 0)


def ingest_and_persist(
    session: Session,
    source_path: str | Path,
    document_id: str,
    *,
    embedder: Embedder,
    indexer: IndexerLike,
    kb_id: str,
    tenant_id: str = "t1",
    dept: str = "edu",
    level: str = "internal",
    current_version: int | None = None,
    engine: str = ENGINE_LAYOUT,
    chunk_params: ChunkParams | None = None,
    image_store=None,
    ir_store: IRStore | None = None,
    ocr_service=None,
    vision_service=None,
    options=None,
    dry_run: bool = False,
    mirror_chunks: bool = True,
    commit: bool = True,
) -> tuple[IngestResult, dict[str, int]]:
    """跑流水线；成功则落结构表、写 IR 文件、切 active_version。

    返回 (IngestResult, artifacts)。artifacts 为空表示没有落库（dry-run 或未通过校验）。
    """
    if current_version is None:
        current_version = load_active_version(session, document_id)

    result = run_ingest(
        source_path,
        document_id,
        embedder=embedder,
        indexer=indexer,
        kb_id=kb_id,
        tenant_id=tenant_id,
        dept=dept,
        level=level,
        current_version=current_version,
        engine=engine,
        chunk_params=chunk_params,
        image_store=image_store,
        ocr_service=ocr_service,
        vision_service=vision_service,
        options=options,
        dry_run=dry_run,
    )

    if dry_run or not result.ok:
        return result, {}

    version = result.plan.to_version
    artifacts = save_parse_artifacts(session, result.ir, version)

    if mirror_chunks:
        artifacts["chunks"] = mirror_child_chunks(session, document_id, kb_id, result.chunks)

    if ir_store is not None:
        saved_path = ir_store.save(result.ir)
        if saved_path is None:
            result.warnings.append("IR 超出大小上限，未落盘（结构表已写入）")

    activate_version(
        session,
        document_id,
        version,
        parser_name=result.ir.parser_name,
        parser_version=result.ir.parser_version,
        chunk_strategy_version="v2",
    )

    if commit:
        session.commit()

    result.stats["artifacts"] = artifacts
    result.stats["active_version"] = version
    return result, artifacts
