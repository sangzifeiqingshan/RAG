"""入库流水线（B8b）：解析 → 富化 → 分块 → 向量化 → 写索引 → 校验计划。

**依赖通过参数注入**（embedder / indexer / image_store / ocr / vision），所以：
- 线上用真实 bge-m3 + Milvus；
- 测试用假实现，不需要数据库也能验证"计数、版本、extras、回退"等逻辑。

这条流水线只做编排，不做 IO 细节；任何一步失败按"可降级/不可降级"分别处理：
- 视觉/OCR 失败：降级，继续入库（记 warning）；
- 解析失败：`parse_to_ir` 内部已回退 legacy，仍失败才抛；
- 向量化/写索引失败：整体失败（没写进去就不能算成功）。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

from app.services.ingest.incremental import content_hash
from app.services.ingest.ir.schema import DocumentIR
from app.services.ingest.parser_registry import ENGINE_LAYOUT, parse_to_ir
from app.services.ingest.structure_splitter import StructuredChunk, split_ir
from app.services.ingest.versioning import (
    ActivationCheck,
    ShadowPlan,
    check_activation,
    plan_shadow,
)

Embedder = Callable[[list[str]], list[dict[str, Any]]]


class IndexerLike(Protocol):
    def upsert_chunks(
        self,
        chunks,
        vectors,
        kb_id: str,
        tenant_id: str,
        dept: str,
        level: str,
        version: int,
        content_hashes,
        doc_type: str = "",
        doc_date: str = "",
        extras=None,
    ) -> int: ...


@dataclass(slots=True)
class ChunkParams:
    child_size: int = 300
    child_overlap: int = 60
    parent_size: int = 1200
    min_chunk_chars: int = 80


@dataclass(slots=True)
class IngestResult:
    document_id: str
    ir: DocumentIR
    plan: ShadowPlan
    chunks: list[StructuredChunk] = field(default_factory=list)
    written: int = 0
    activation: ActivationCheck | None = None
    warnings: list[str] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        if self.written == 0 and self.chunks:
            return False
        return self.activation is None or self.activation.ok


def _count_by(chunks: list[StructuredChunk], attr: str) -> dict[str, int]:
    counter: dict[str, int] = {}
    for chunk in chunks:
        key = str(getattr(chunk, attr, "") or "unknown")
        counter[key] = counter.get(key, 0) + 1
    return counter


def run_ingest(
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
    ocr_service=None,
    vision_service=None,
    options=None,
    dry_run: bool = False,
) -> IngestResult:
    """跑完整入库流程；返回 IR、chunks、写入数量与激活校验。"""
    params = chunk_params or ChunkParams()
    warnings: list[str] = []

    image_sink = image_store.sink() if image_store is not None else None
    ir = parse_to_ir(
        source_path,
        document_id,
        engine=engine,
        image_sink=image_sink,
        ocr_service=ocr_service,
        options=options,
    )
    warnings.extend(ir.warnings)

    if vision_service is not None and hasattr(vision_service, "is_available"):
        from app.services.ingest.vision.enrich import enrich_ir_images

        vision_stats = enrich_ir_images(ir, vision_service)
        ir.stats["vision"] = vision_stats
        if vision_stats.get("failed"):
            warnings.append(f"有 {vision_stats['failed']} 张图片未生成描述（已降级）")

    chunks = split_ir(ir, **asdict(params))
    plan = plan_shadow(document_id, current_version)

    stats: dict[str, Any] = {
        "chunks": len(chunks),
        "by_type": _count_by(chunks, "block_type"),
        "by_kind": _count_by(chunks, "chunk_type"),
        "ir_blocks": len(ir.blocks),
        "parser": f"{ir.parser_name}@{ir.parser_version}",
        "engine": engine,
        "version": plan.to_version,
    }

    if not chunks:
        warnings.append("没有产出任何 chunk（可能文档为空或全是模板内容）")
        return IngestResult(
            document_id=document_id,
            ir=ir,
            plan=plan,
            chunks=[],
            written=0,
            activation=check_activation(expected_chunks=0, actual_vectors=0),
            warnings=warnings,
            stats=stats,
        )

    if dry_run:
        return IngestResult(
            document_id=document_id,
            ir=ir,
            plan=plan,
            chunks=chunks,
            written=0,
            activation=None,
            warnings=warnings,
            stats={**stats, "dry_run": True},
        )

    texts = [chunk.text for chunk in chunks]
    vectors = embedder(texts)
    if len(vectors) != len(chunks):
        raise ValueError(f"向量数与 chunk 数不一致：{len(vectors)} != {len(chunks)}")

    digests = [content_hash(text) for text in texts]
    extras = [{**chunk.extra(), "parser_version": ir.parser_version} for chunk in chunks]

    written = indexer.upsert_chunks(
        chunks,
        vectors,
        kb_id=kb_id,
        tenant_id=tenant_id,
        dept=dept,
        level=level,
        version=plan.to_version,
        content_hashes=digests,
        doc_type=ir.file_type,
        extras=extras,
    )

    activation = check_activation(expected_chunks=len(chunks), actual_vectors=written)
    if not activation.ok:
        warnings.append("激活校验未通过：" + "；".join(activation.reasons))

    return IngestResult(
        document_id=document_id,
        ir=ir,
        plan=plan,
        chunks=chunks,
        written=written,
        activation=activation,
        warnings=warnings,
        stats=stats,
    )
