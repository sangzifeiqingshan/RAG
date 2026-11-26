"""文档级入库：把 V2 解析引擎接到业务链路（P0）。

与 `pipeline.run_ingest` 的区别：
- `run_ingest` 是"解析→分块→向量"的纯编排，不写 MySQL 结构表；
- 本模块负责**一次真实入库的完整落地**：解析 → 分块 → 向量 → 父块 → 结构表
  → 子块镜像 → 版本激活，并在"写入数量不一致"时**拒绝激活**。

依赖全部可注入（indexer / embedder / image_store / vision / ir_store），
所以既可跑真实 Milvus+MySQL，也可在测试里用替身。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy.orm import Session

from app.services.ingest.embedder import embed_texts
from app.services.ingest.incremental import content_hash
from app.services.ingest.indexer import MilvusIndexer
from app.services.ingest.parent_store import save_parents_versioned
from app.services.ingest.parser_registry import ENGINE_LAYOUT, parse_to_ir
from app.services.ingest.persist import activate_version, save_parse_artifacts
from app.services.ingest.pipeline_db import mirror_child_chunks
from app.services.ingest.structure_splitter import StructuredChunk, split_ir

log = logging.getLogger(__name__)


@dataclass(slots=True)
class LayoutOutcome:
    ir: object                      # DocumentIR
    chunks: list[StructuredChunk] = field(default_factory=list)
    written: int = 0
    deleted: int = 0
    version: int = 1
    warnings: list[str] = field(default_factory=list)

    @property
    def children(self) -> list[StructuredChunk]:
        return [item for item in self.chunks if item.chunk_type == "child"]

    @property
    def parents(self) -> list[StructuredChunk]:
        return [item for item in self.chunks if item.chunk_type == "parent"]


class VectorCountMismatch(RuntimeError):
    """写入向量数与 chunk 数不一致：不允许激活新版本。"""


def ingest_layout(
    session: Session,
    *,
    doc_id: str,
    kb_id: str,
    stored_path: str | Path,
    doc_type: str,
    doc_date: str,
    version: int,
    child_size: int,
    child_overlap: int,
    parent_size: int,
    min_chunk_chars: int,
    tenant_id: str = "t1",
    dept: str = "edu",
    level: str = "internal",
    tombstones: set[str] | None = None,
    indexer=None,          # noqa: ANN001 - 可注入
    embedder=None,         # noqa: ANN001
    image_store=None,      # noqa: ANN001
    ir_store=None,         # noqa: ANN001
    vision_service=None,   # noqa: ANN001
    ocr_service=None,      # noqa: ANN001
    options=None,          # noqa: ANN001
) -> LayoutOutcome:
    """用 V2 引擎完成一次入库；任何一步失败都抛异常（由调用方回滚事务）。"""
    tombstones = tombstones or set()
    warnings: list[str] = []

    image_sink = image_store.sink() if image_store is not None else None
    ir = parse_to_ir(
        stored_path,
        doc_id,
        engine=ENGINE_LAYOUT,
        image_sink=image_sink,
        ocr_service=ocr_service,
        options=options,
    )
    warnings.extend(ir.warnings)
    if not ir.blocks:
        raise ValueError("V2 解析未产出任何块（可能是空文件或解析失败）")

    if vision_service is not None:
        from app.services.ingest.vision.enrich import enrich_ir_images

        stats = enrich_ir_images(ir, vision_service)
        ir.stats["vision"] = stats
        if stats.get("failed"):
            warnings.append(f"有 {stats['failed']} 张图片未生成描述（已降级）")

    chunks = split_ir(
        ir,
        child_size=child_size,
        child_overlap=child_overlap,
        parent_size=parent_size,
        min_chunk_chars=min_chunk_chars,
        # 版本 > 1 时给 chunk_id 加命名空间：parent_chunks 以 parent_id 为主键，
        # 不加会让新旧版本的父块 ID 撞车（实测报 Duplicate entry）
        id_namespace="" if version <= 1 else f"v{version}",
    )
    children = [item for item in chunks if item.chunk_type == "child"]
    if not children:
        raise ValueError("结构分块未产出 child（可能全是页眉页脚等模板内容）")

    keep: list[StructuredChunk] = []
    for chunk in children:
        if content_hash(chunk.text) in tombstones:
            continue  # 用户删过的块不写回
        keep.append(chunk)
    if not keep:
        raise ValueError("所有分块都命中墓碑（已删除），无可写入内容")

    own_indexer = indexer is None
    indexer = indexer or MilvusIndexer()
    embed = embedder or embed_texts
    written = 0
    try:
        if hasattr(indexer, "ensure_collection"):
            indexer.ensure_collection()
        batch_size = 16
        for offset in range(0, len(keep), batch_size):
            window = keep[offset : offset + batch_size]
            vectors = embed([item.text for item in window])
            if len(vectors) != len(window):
                raise VectorCountMismatch(
                    f"向量数不一致：{len(vectors)} != {len(window)}（批次 {offset}）"
                )
            written += indexer.upsert_chunks(
                chunks=window,
                vectors=vectors,
                kb_id=kb_id,
                tenant_id=tenant_id,
                dept=dept,
                level=level,
                version=version,
                content_hashes=[content_hash(item.text) for item in window],
                doc_type=doc_type,
                doc_date=doc_date,
                extras=[
                    {**item.extra(), "parser_version": ir.parser_version} for item in window
                ],
            )
    finally:
        if own_indexer:
            indexer.close()

    # 立即可检索：Milvus 是最终一致性，不 flush 的话紧接着的召回可能看不到新向量
    if written and hasattr(indexer, "flush"):
        indexer.flush()

    # 双写校验：Milvus 实际写入数必须等于待写数，否则不激活
    if written != len(keep):
        raise VectorCountMismatch(
            f"Milvus 写入 {written} 条，应写入 {len(keep)} 条，拒绝激活版本 {version}"
        )

    parents = [item for item in chunks if item.chunk_type == "parent"]
    save_parents_versioned(
        doc_id,
        kb_id,
        parents,
        tenant_id=tenant_id,
        dept=dept,
        level=level,
        version=version,
        session=session,
    )
    artifacts = save_parse_artifacts(session, ir, version)
    artifacts["chunks"] = mirror_child_chunks(session, doc_id, kb_id, chunks)

    if ir_store is not None:
        if ir_store.save(ir) is None:
            warnings.append("IR 超出大小上限，未落盘（结构表已写入）")

    activate_version(
        session,
        doc_id,
        version,
        parser_name=ir.parser_name,
        parser_version=ir.parser_version,
        chunk_strategy_version="v2",
    )

    log.info(
        "layout 入库完成 doc=%s version=%s blocks=%s children=%s written=%s",
        doc_id,
        version,
        len(ir.blocks),
        len(keep),
        written,
    )
    return LayoutOutcome(
        ir=ir,
        chunks=chunks,
        written=written,
        deleted=0,
        version=version,
        warnings=warnings,
    )
