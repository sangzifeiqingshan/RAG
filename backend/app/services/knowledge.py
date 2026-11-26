"""知识库、文档、分块的应用服务。

职责边界：本模块只做「业务编排」，不实现解析、分块、向量化本身——
那些能力在 `services/ingest/` 下。这里负责把它们串成一次可回滚的上传流程，
并维护 Milvus 与 MySQL 两侧的一致性。
"""

from __future__ import annotations

import hashlib
import time
import uuid
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.core.settings import get_settings
from app.models.document import ParentChunk
from app.models.faq import FaqPair
from app.models.kb import Document, DocumentChunk, KnowledgeBase
from app.schemas.document import Chunk
from app.services.ingest.caption import enrich_images
from app.services.ingest.embedder import embed_texts
from app.services.ingest.incremental import content_hash, plan_incremental
from app.services.ingest.indexer import MilvusIndexer
from app.services.ingest.parent_store import save_parents
from app.services.ingest.parsers import SUPPORTED_SUFFIXES, parse_document
from app.services.ingest.splitter import count_tokens, split_parent_child
from app.services.retrieve.recall import invalidate_bm25

log = get_logger("services.knowledge")

MAX_FILE_BYTES = 50 * 1024 * 1024

# 与 scripts/ingest.py 的入库标签保持一致，否则同一批文档的权限过滤会分裂
DEFAULT_DEPT = "edu"
DEFAULT_LEVEL = "internal"


class KnowledgeError(RuntimeError):
    """知识库操作失败，携带可直接展示给用户的中文原因。"""


def _new_kb_id() -> str:
    return f"kb_{uuid.uuid4().hex[:10]}"


def _doc_id_for(kb_id: str, filename: str) -> str:
    """文档 ID 由 (知识库, 文件名) 派生。

    同一知识库内重新上传同名文件视为更新同一文档，增量 diff 才能生效；
    不同知识库的同名文件互不影响。
    """
    digest = hashlib.sha1(f"{kb_id}/{filename}".encode()).hexdigest()[:8]
    stem = Path(filename).stem.replace(" ", "_")[:40]
    return f"{stem}_{digest}"


def iso_time(value) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S") if value else ""


# ---------------------------------------------------------------- 知识库


def create_kb(session: Session, owner_id: int, name: str, description: str) -> KnowledgeBase:
    name = name.strip()
    if not name:
        raise KnowledgeError("知识库名称不能为空")
    exists = session.scalar(
        select(KnowledgeBase).where(KnowledgeBase.owner_id == owner_id, KnowledgeBase.name == name)
    )
    if exists is not None:
        raise KnowledgeError(f"知识库「{name}」已存在")
    kb = KnowledgeBase(
        kb_id=_new_kb_id(), name=name, description=description.strip(), owner_id=owner_id
    )
    session.add(kb)
    session.commit()
    session.refresh(kb)
    return kb


def list_kbs(session: Session, owner_id: int) -> list[KnowledgeBase]:
    return list(
        session.scalars(
            select(KnowledgeBase)
            .where(KnowledgeBase.owner_id == owner_id)
            .order_by(KnowledgeBase.created_at.desc())
        )
    )


def get_kb(session: Session, kb_id: str, owner_id: int) -> KnowledgeBase:
    kb = session.scalar(
        select(KnowledgeBase).where(
            KnowledgeBase.kb_id == kb_id, KnowledgeBase.owner_id == owner_id
        )
    )
    if kb is None:
        raise KnowledgeError("知识库不存在或无权访问")
    return kb


def refresh_kb_counts(session: Session, kb: KnowledgeBase) -> None:
    kb.doc_count = int(
        session.scalar(select(func.count()).select_from(Document).where(Document.kb_id == kb.kb_id))
        or 0
    )
    kb.chunk_count = int(
        session.scalar(
            select(func.count())
            .select_from(DocumentChunk)
            .where(DocumentChunk.kb_id == kb.kb_id, DocumentChunk.deleted.is_(False))
        )
        or 0
    )
    session.commit()


def delete_kb(session: Session, kb_id: str, owner_id: int) -> None:
    kb = get_kb(session, kb_id, owner_id)
    for doc in session.scalars(select(Document).where(Document.kb_id == kb_id)).all():
        _purge_document(session, doc, remove_file=True)
    session.delete(kb)
    session.commit()


# ---------------------------------------------------------------- 文档


def _purge_document(session: Session, doc: Document, remove_file: bool) -> None:
    """删除文档及其在所有存储中的痕迹。向量库失败不阻断元数据清理。"""
    try:
        indexer = MilvusIndexer()
        try:
            indexer.delete_doc(doc.doc_id)
        finally:
            indexer.close()
    except Exception:  # noqa: BLE001
        log.warning("向量库删除失败，继续清理元数据：doc_id={}", doc.doc_id)

    # BM25 索引缓存里还有这份文档的 chunk，不失效会继续被检索到
    invalidate_bm25()

    # P1：解析产物（4 表）与语义缓存同步清理，避免残留结构与陈旧答案
    from app.services.ingest.persist import (
        active_versions_for_kbs,
        purge_parse_artifacts,
    )
    from app.services.qa_cache import drop as drop_cache
    from app.services.qa_cache import version_signature

    # 删除会改变 kb 的版本签名：清理"删除前"与"删除后"两个缓存键
    try:
        sig_before = version_signature(active_versions_for_kbs(session, [doc.kb_id]))
        drop_cache([doc.kb_id], sig_before)
        drop_cache([doc.kb_id])
    except Exception:  # noqa: BLE001
        log.warning("语义缓存清理失败 kb={}", doc.kb_id)

    try:
        purge_parse_artifacts(session, doc.doc_id)
    except Exception:  # noqa: BLE001 - 清理失败不阻断主流程
        log.warning("解析产物清理失败 doc={}", doc.doc_id)
    try:
        drop_cache([doc.kb_id])
    except Exception:  # noqa: BLE001
        log.warning("语义缓存清理失败 kb={}", doc.kb_id)

    session.query(ParentChunk).filter(ParentChunk.doc_id == doc.doc_id).delete()
    session.query(DocumentChunk).filter(DocumentChunk.doc_id == doc.doc_id).delete()
    if remove_file:
        path = Path(doc.stored_path)
        path.unlink(missing_ok=True)
    session.delete(doc)
    session.commit()

    try:
        sig_after = version_signature(active_versions_for_kbs(session, [doc.kb_id]))
        drop_cache([doc.kb_id], sig_after)
    except Exception:  # noqa: BLE001
        log.warning("删除后缓存签名清理失败 kb={}", doc.kb_id)


def list_documents(session: Session, kb_id: str, owner_id: int) -> list[Document]:
    get_kb(session, kb_id, owner_id)
    return list(
        session.scalars(
            select(Document).where(Document.kb_id == kb_id).order_by(Document.created_at.desc())
        )
    )


def get_document(session: Session, doc_id: str, owner_id: int) -> Document:
    doc = session.scalar(
        select(Document).where(Document.doc_id == doc_id, Document.owner_id == owner_id)
    )
    if doc is None:
        raise KnowledgeError("文档不存在或无权访问")
    return doc


def delete_document(session: Session, doc_id: str, owner_id: int) -> None:
    doc = get_document(session, doc_id, owner_id)
    kb = session.scalar(select(KnowledgeBase).where(KnowledgeBase.kb_id == doc.kb_id))
    _purge_document(session, doc, remove_file=True)
    if kb is not None:
        refresh_kb_counts(session, kb)


def ingest_document(
    session: Session,
    kb: KnowledgeBase,
    owner_id: int,
    filename: str,
    payload: bytes,
    chunk_size: int,
    chunk_overlap: int,
    retrieval_mode: str,
    *,
    engine: str | None = None,
    indexer=None,   # noqa: ANN001 - 可注入（测试用替身）
    embedder=None,  # noqa: ANN001
    ocr_service=None,   # noqa: ANN001 - 可注入（评测时对扫描样本启用 OCR）
    vision_service=None,  # noqa: ANN001
    image_store=None,   # noqa: ANN001
) -> tuple[Document, int, int, list[str]]:
    """上传并入库。返回 (文档, 写入块数, 删除块数, 警告)。"""
    suffix = Path(filename).suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        supported = "、".join(sorted(item.lstrip(".") for item in SUPPORTED_SUFFIXES))
        raise KnowledgeError(f"不支持的文件类型 {suffix or '(无扩展名)'}，支持：{supported}")
    if not payload:
        raise KnowledgeError("文件内容为空")
    if len(payload) > MAX_FILE_BYTES:
        raise KnowledgeError("文件超过 50MB 上限")
    if chunk_overlap >= chunk_size:
        raise KnowledgeError("重叠大小必须小于切块大小")

    cfg = get_settings()
    spec = cfg.spec
    safe_name = Path(filename).name
    doc_id = _doc_id_for(kb.kb_id, safe_name)

    target_dir = cfg.upload_dir / kb.kb_id
    target_dir.mkdir(parents=True, exist_ok=True)
    stored_path = target_dir / safe_name
    stored_path.write_bytes(payload)

    engine_name = (engine or spec.parsing.engine or "legacy").strip().lower()
    if engine_name == "layout":
        return _ingest_with_layout(
            session,
            kb,
            owner_id,
            doc_id,
            safe_name,
            stored_path,
            suffix,
            payload,
            chunk_size,
            chunk_overlap,
            retrieval_mode,
            spec,
            indexer=indexer,
            embedder=embedder,
            ocr_service=ocr_service,
            vision_service=vision_service,
            image_store=image_store,
        )

    try:
        parsed = parse_document(stored_path)
    except Exception as exc:  # noqa: BLE001
        stored_path.unlink(missing_ok=True)
        raise KnowledgeError(f"文档解析失败：{type(exc).__name__}") from exc

    if not parsed.blocks:
        stored_path.unlink(missing_ok=True)
        raise KnowledgeError("未能从文档中提取到文本内容")

    # 图片 / 图表走多模态描述，把图片补成可检索的中文文本；
    # 关闭多模态或调用失败只置告警、不阻断，文档仍以其余文本入库。
    parsed = enrich_images(parsed)

    # 图片经多模态 Caption 后应产出描述文本；若仍无任何有效文本（Caption 失败或未启用），
    # 无法建索引，给出真实原因而非"切块结果为空"这种误导提示。
    if not any(block.text.strip() for block in parsed.blocks):
        stored_path.unlink(missing_ok=True)
        raise KnowledgeError(
            "未能为图片生成可入库的描述文本（多模态 Caption 未启用或视觉模型不可用）；"
            "请上传含文字的文档（PDF/PPT/Word/Markdown）"
        )

    chunks = split_parent_child(
        parsed.blocks,
        doc_id=doc_id,
        child_size=chunk_size,
        child_overlap=chunk_overlap,
        parent_size=max(spec.chunk_strategy.parent_size, chunk_size * 2),
        min_chunk_chars=spec.chunk_strategy.min_chunk_chars,
    )
    parents = [item for item in chunks if item.chunk_type == "parent"]
    children = [item for item in chunks if item.chunk_type == "child"]
    if not children:
        stored_path.unlink(missing_ok=True)
        raise KnowledgeError("切块结果为空，请调大切块大小")

    doc_type = suffix.lstrip(".")
    if doc_type in {"png", "jpg", "jpeg", "bmp", "webp"}:
        doc_type = "image"
    doc_date = time.strftime("%Y-%m-%d", time.localtime(stored_path.stat().st_mtime))

    tombstones = {
        row.content_hash
        for row in session.scalars(
            select(DocumentChunk).where(
                DocumentChunk.doc_id == doc_id, DocumentChunk.deleted.is_(True)
            )
        )
    }

    indexer = MilvusIndexer()
    written = 0
    deleted = 0
    try:
        indexer.ensure_collection()
        existing = indexer.existing_hashes(doc_id)
        plan = plan_incremental(children, existing)

        # 用户手动删除过的块不再写回，否则删除操作会被下一次上传抹掉
        keep: list[Chunk] = []
        keep_hashes: list[str] = []
        for chunk, digest in zip(plan.to_write, plan.to_write_hashes, strict=True):
            if digest in tombstones:
                continue
            keep.append(chunk)
            keep_hashes.append(digest)

        batch = spec.embedding_model.dense.batch_size
        for offset in range(0, len(keep), batch):
            window = keep[offset : offset + batch]
            vectors = embed_texts([item.text for item in window])
            written += indexer.upsert_chunks(
                chunks=window,
                vectors=vectors,
                kb_id=kb.kb_id,
                tenant_id=kb.tenant_id,
                dept=DEFAULT_DEPT,
                level=DEFAULT_LEVEL,
                version=1,
                content_hashes=keep_hashes[offset : offset + batch],
                doc_type=doc_type,
                doc_date=doc_date,
            )

        stale = [digest for digest in plan.to_delete_hashes if digest not in tombstones]
        if stale:
            deleted = indexer.delete_hashes(doc_id, stale)

        # 立即可检索：与 V2 路径一致（Milvus 最终一致性）
        if written and hasattr(indexer, "flush"):
            indexer.flush()
    finally:
        indexer.close()

    # 新 chunk 已写入 Milvus，BM25 缓存是旧语料建的索引，必须失效，
    # 否则刚上传的文档要等下次进程重启才可能被 BM25 召回。
    invalidate_bm25()

    save_parents(doc_id, kb.kb_id, parents, tenant_id=kb.tenant_id, version=1)

    hashes = [content_hash(item.text) for item in children]

    # 先落文档主记录：document_chunks.doc_id 有外键约束，子块不能先插
    doc = session.get(Document, doc_id)
    if doc is None:
        doc = Document(doc_id=doc_id, kb_id=kb.kb_id, owner_id=owner_id, filename=safe_name)
        session.add(doc)

    doc.stored_path = str(stored_path)
    doc.doc_type = doc_type
    doc.file_size = len(payload)
    doc.file_hash = hashlib.sha256(payload).hexdigest()
    doc.status = "parsed"
    doc.error_message = ""
    doc.page_count = parsed.page_count
    doc.parent_count = len(parents)
    doc.child_count = len(
        [item for item, digest in zip(children, hashes, strict=True) if digest not in tombstones]
    )
    doc.chunk_size = chunk_size
    doc.chunk_overlap = chunk_overlap
    doc.retrieval_mode = retrieval_mode
    session.flush()

    # 重建分块镜像：墓碑行保留，其余按当前切块结果覆盖
    session.query(DocumentChunk).filter(
        DocumentChunk.doc_id == doc_id, DocumentChunk.deleted.is_(False)
    ).delete()
    session.add_all(
        [
            DocumentChunk(
                chunk_id=item.chunk_id,
                doc_id=doc_id,
                kb_id=kb.kb_id,
                parent_id=item.parent_id or "",
                ordinal=index,
                text=item.text,
                page_no=item.page_no,
                char_start=item.char_start,
                char_end=item.char_end,
                token_count=item.token_count,
                content_hash=digest,
            )
            for index, (item, digest) in enumerate(zip(children, hashes, strict=True))
            if digest not in tombstones
        ]
    )
    session.commit()
    session.refresh(doc)

    refresh_kb_counts(session, kb)
    return doc, written, deleted, parsed.warnings




def _ingest_with_layout(
    session: Session,
    kb: KnowledgeBase,
    owner_id: int,
    doc_id: str,
    safe_name: str,
    stored_path: Path,
    suffix: str,
    payload: bytes,
    chunk_size: int,
    chunk_overlap: int,
    retrieval_mode: str,
    spec,  # noqa: ANN001 - TaskSpec
    *,
    indexer=None,   # noqa: ANN001
    embedder=None,  # noqa: ANN001
    ocr_service=None,  # noqa: ANN001
    vision_service=None,  # noqa: ANN001
    image_store=None,  # noqa: ANN001
) -> tuple[Document, int, int, list[str]]:
    """V2 引擎入库：解析→结构分块→向量→父块→结构表→镜像→激活。"""
    from app.services.ingest.document_pipeline import ingest_layout
    from app.services.ingest.ir_store import IRStore
    from app.services.ingest.persist import load_active_version
    from app.services.ingest.versioning import next_version

    cfg = get_settings()
    file_hash = hashlib.sha256(payload).hexdigest()
    current_version = load_active_version(session, doc_id)

    existing = session.get(Document, doc_id)
    if existing is not None and current_version and existing.file_hash == file_hash:
        log.info("内容未变化，跳过重解析 doc=%s version=%s", doc_id, current_version)
        return existing, 0, 0, ["文件内容与当前版本一致，未创建新版本"]

    doc_type = suffix.lstrip(".")
    if doc_type in {"png", "jpg", "jpeg", "bmp", "webp"}:
        doc_type = "image"
    doc_date = time.strftime("%Y-%m-%d", time.localtime(stored_path.stat().st_mtime))

    tombstones = {
        row.content_hash
        for row in session.scalars(
            select(DocumentChunk).where(
                DocumentChunk.doc_id == doc_id, DocumentChunk.deleted.is_(True)
            )
        )
    }

    # 先落文档主记录：document_chunks.doc_id 有外键约束，镜像必须晚于主记录插入。
    # 这里用 status="parsing" 占位，失败时随事务一起回滚，不会留下"半个文档"。
    doc = session.get(Document, doc_id)
    if doc is None:
        doc = Document(doc_id=doc_id, kb_id=kb.kb_id, owner_id=owner_id, filename=safe_name)
        session.add(doc)
    doc.stored_path = str(stored_path)
    doc.doc_type = doc_type
    doc.file_size = len(payload)
    doc.file_hash = file_hash
    doc.status = "parsing"
    doc.error_message = ""
    doc.chunk_size = chunk_size
    doc.chunk_overlap = chunk_overlap
    doc.retrieval_mode = retrieval_mode
    session.flush()

    data_dir = Path(cfg.upload_dir).parent
    # 注意：image_store / vision_service / ocr_service 都是**注入参数**，
    # 这里只在为 None 时按配置兜底创建；不能先置 None 覆盖注入值（曾因此丢掉 OCR）。
    created_vision = False
    created_ocr = False
    indexer_obj = indexer
    image_store = image_store
    try:
        from app.services.ingest.images.store import ImageStore

        if image_store is None:
            image_store = ImageStore(data_dir / "images")

        if vision_service is None and getattr(spec.parsing, "vision_enabled", False):
            from app.services.ingest.vision import QwenVisionProvider, VisionCache, VisionService

            vision_service = VisionService(
                QwenVisionProvider(),
                VisionCache(data_dir / "vision_cache.json"),
                max_calls_per_doc=getattr(spec.parsing, "max_vision_calls", 20),
            )
            created_vision = True

        if ocr_service is None and getattr(spec.parsing, "ocr_enabled", False):
            from app.services.ingest.ocr import OcrService, RapidOcrProvider

            ocr_service = OcrService(RapidOcrProvider())
            created_ocr = True

        outcome = ingest_layout(
            session,
            doc_id=doc_id,
            kb_id=kb.kb_id,
            stored_path=stored_path,
            doc_type=doc_type,
            doc_date=doc_date,
            version=next_version(current_version),
            child_size=chunk_size,
            child_overlap=chunk_overlap,
            parent_size=max(spec.chunk_strategy.parent_size, chunk_size * 2),
            min_chunk_chars=spec.chunk_strategy.min_chunk_chars,
            tenant_id=kb.tenant_id,
            dept=DEFAULT_DEPT,
            level=DEFAULT_LEVEL,
            tombstones=tombstones,
            indexer=indexer_obj,
            embedder=embedder,
            image_store=image_store,
            ir_store=IRStore(data_dir / "ir"),
            vision_service=vision_service,
            ocr_service=ocr_service,
        )
    except Exception as exc:  # noqa: BLE001 - 失败必须回滚且不激活
        session.rollback()
        log.warning("V2 入库失败 doc=%s：%s: %s", doc_id, type(exc).__name__, exc)
        raise KnowledgeError(f"文档解析或入库失败（引擎 layout）：{exc}") from exc
    finally:
        # 只关闭本函数创建的服务，不关闭调用方注入的
        if created_vision and vision_service is not None:
            vision_service.close()
        if created_ocr and ocr_service is not None:
            ocr_service.close()

    invalidate_bm25()

    doc.status = "parsed"
    doc.page_count = outcome.ir.page_count
    doc.parent_count = len(outcome.parents)
    doc.child_count = len(outcome.children)
    doc.chunk_size = chunk_size
    doc.chunk_overlap = chunk_overlap
    doc.retrieval_mode = retrieval_mode
    session.commit()
    session.refresh(doc)
    refresh_kb_counts(session, kb)

    # P1：可选的旧版本向量清理（默认保留，供对照/回滚）
    if not getattr(spec.parsing, "keep_old_versions", True):
        try:
            from app.services.ingest.pipeline_db import retire_older_versions

            cleanup = MilvusIndexer()
            try:
                removed = retire_older_versions(cleanup, doc_id, outcome.version)
            finally:
                cleanup.close()
            if removed:
                log.info("已清理旧版本向量 doc=%s removed={} keep={}", doc_id)
        except Exception:  # noqa: BLE001 - 清理失败不影响入库结果
            log.warning("旧版本向量清理失败 doc={}", doc_id)

    log.info(
        "V2 入库成功 doc=%s version=%s children=%s written=%s",
        doc_id,
        outcome.version,
        len(outcome.children),
        outcome.written,
    )
    return doc, outcome.written, outcome.deleted, outcome.warnings


# ---------------------------------------------------------------- 分块


def list_chunks(
    session: Session, doc_id: str, owner_id: int, page: int, size: int
) -> tuple[list[DocumentChunk], int]:
    get_document(session, doc_id, owner_id)
    total = int(
        session.scalar(
            select(func.count())
            .select_from(DocumentChunk)
            .where(DocumentChunk.doc_id == doc_id, DocumentChunk.deleted.is_(False))
        )
        or 0
    )
    rows = list(
        session.scalars(
            select(DocumentChunk)
            .where(DocumentChunk.doc_id == doc_id, DocumentChunk.deleted.is_(False))
            .order_by(DocumentChunk.ordinal)
            .offset((page - 1) * size)
            .limit(size)
        )
    )
    return rows, total


def _get_chunk(session: Session, chunk_id: str, owner_id: int) -> DocumentChunk:
    chunk = session.scalar(
        select(DocumentChunk).where(
            DocumentChunk.chunk_id == chunk_id, DocumentChunk.deleted.is_(False)
        )
    )
    if chunk is None:
        raise KnowledgeError("分块不存在或已删除")
    get_document(session, chunk.doc_id, owner_id)
    return chunk


def _reembed_chunk(doc: Document, chunk: DocumentChunk, text: str) -> None:
    indexer = MilvusIndexer()
    try:
        vectors = embed_texts([text])
        indexer.upsert_chunks(
            chunks=[
                Chunk(
                    chunk_id=chunk.chunk_id,
                    doc_id=chunk.doc_id,
                    chunk_type="child",
                    text=text,
                    page_no=chunk.page_no,
                    char_start=chunk.char_start,
                    char_end=chunk.char_end,
                    token_count=count_tokens(text),
                    parent_id=chunk.parent_id,
                )
            ],
            vectors=vectors,
            kb_id=chunk.kb_id,
            tenant_id=doc.tenant_id,
            dept=doc.dept,
            level=doc.level,
            version=1,
            content_hashes=[content_hash(text)],
            doc_type=doc.doc_type,
            doc_date=doc.created_at.strftime("%Y-%m-%d") if doc.created_at else "",
        )
    finally:
        indexer.close()


def update_chunk(session: Session, chunk_id: str, owner_id: int, text: str) -> DocumentChunk:
    chunk = _get_chunk(session, chunk_id, owner_id)
    doc = get_document(session, chunk.doc_id, owner_id)
    text = text.strip()
    if not text:
        raise KnowledgeError("分块内容不能为空")

    _reembed_chunk(doc, chunk, text)

    chunk.text = text
    chunk.content_hash = content_hash(text)
    chunk.token_count = count_tokens(text)
    chunk.edited = True
    session.commit()
    session.refresh(chunk)
    return chunk


def delete_chunk(session: Session, chunk_id: str, owner_id: int) -> None:
    chunk = _get_chunk(session, chunk_id, owner_id)
    doc = get_document(session, chunk.doc_id, owner_id)

    try:
        indexer = MilvusIndexer()
        try:
            indexer.delete_chunk_ids([chunk.chunk_id])
        finally:
            indexer.close()
    except Exception as exc:  # noqa: BLE001
        raise KnowledgeError("向量库删除失败，请稍后重试") from exc

    # 留墓碑：否则再次上传同一文件时增量逻辑会把这个块重新写回
    chunk.deleted = True
    session.commit()

    kb = session.scalar(select(KnowledgeBase).where(KnowledgeBase.kb_id == doc.kb_id))
    if kb is not None:
        refresh_kb_counts(session, kb)


# ---------------------------------------------------------------- 标准问答对（FAQ）


def list_faqs(session: Session, kb_id: str, owner_id: int) -> list[FaqPair]:
    get_kb(session, kb_id, owner_id)
    return list(session.scalars(select(FaqPair).where(FaqPair.kb_id == kb_id).order_by(FaqPair.id)))


def create_faq(session: Session, kb_id: str, owner_id: int, question: str, answer: str) -> FaqPair:
    get_kb(session, kb_id, owner_id)
    faq = FaqPair(
        kb_id=kb_id,
        owner_id=owner_id,
        question=question.strip(),
        answer=answer.strip(),
    )
    session.add(faq)
    session.commit()
    session.refresh(faq)
    return faq


def update_faq(
    session: Session,
    faq_id: int,
    owner_id: int,
    question: str | None,
    answer: str | None,
    enabled: bool | None,
) -> FaqPair:
    faq = session.scalar(select(FaqPair).where(FaqPair.id == faq_id))
    if faq is None:
        raise KnowledgeError("问答对不存在")
    if faq.owner_id != owner_id:
        raise KnowledgeError("问答对不存在或无权访问")
    if question is not None:
        faq.question = question.strip()
    if answer is not None:
        faq.answer = answer.strip()
    if enabled is not None:
        faq.enabled = enabled
    session.commit()
    session.refresh(faq)
    return faq


def delete_faq(session: Session, faq_id: int, owner_id: int) -> None:
    faq = session.scalar(select(FaqPair).where(FaqPair.id == faq_id))
    if faq is None:
        raise KnowledgeError("问答对不存在")
    if faq.owner_id != owner_id:
        raise KnowledgeError("问答对不存在或无权访问")
    session.delete(faq)
    session.commit()
