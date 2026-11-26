"""P1 测试：检索版本过滤、缓存版本隔离、删除清理、旧版本清理（真库）。

- MySQL / Milvus / Redis 全部真实运行；
- 用可区分的句子（alpha / beta）断言版本间不串。
"""

from __future__ import annotations

import io
import uuid

import pytest
from app.models.kb import DocumentChunk, KnowledgeBase
from app.models.parsing import (
    DocumentBlockRow,
    DocumentImageRow,
    DocumentParseStateRow,
    DocumentTableRow,
)
from app.models.user import User
from app.services import knowledge
from app.services.ingest.indexer import MilvusIndexer
from app.services.ingest.persist import active_versions_for_kbs, load_active_version
from app.services.ingest.pipeline_db import retire_older_versions
from app.services.qa_cache import drop as drop_cache
from app.services.qa_cache import lookup as cache_lookup
from app.services.qa_cache import store as cache_store
from app.services.qa_cache import version_signature
from app.services.retrieve.filters import QueryFilters, UserContext, build_expr
from app.services.retrieve.pipeline import retrieve
from sqlalchemy import func, select


def docx_bytes(paragraph: str) -> bytes:
    from docx import Document as Docx

    doc = Docx()
    doc.add_heading("版本测试文档", level=1)
    doc.add_paragraph(paragraph)
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


@pytest.fixture()
def org(db_session):
    tag = uuid.uuid4().hex[:8]
    user = User(username=f"p1_{tag}", password_hash="x", is_active=True)
    db_session.add(user)
    db_session.commit()
    kb = KnowledgeBase(kb_id=f"kb_{tag}", name="P1库", owner_id=user.id)
    db_session.add(kb)
    db_session.commit()
    return db_session, kb, user


def _ingest(session, kb, user, filename: str, text: str, engine: str = "layout"):
    return knowledge.ingest_document(
        session,
        kb,
        user.id,
        filename,
        docx_bytes(text),
        chunk_size=300,
        chunk_overlap=60,
        retrieval_mode="hybrid",
        engine=engine,
    )


def _texts(result) -> list[str]:
    return [context.text for context in result.contexts]


# ---------- 检索版本过滤 ----------


def test_retrieval_only_returns_active_version(org) -> None:
    session, kb, user = org
    doc, _, _, _ = _ingest(session, kb, user, "ver.docx", "旧版专用句子 alpha 唯一标识。")
    _ingest(session, kb, user, "ver.docx", "新版专用句子 beta 唯一标识。")

    doc_versions = active_versions_for_kbs(session, [kb.kb_id])
    assert doc_versions.get(doc.doc_id) == 2

    ctx = UserContext(tenant_id=kb.tenant_id, kb_ids=[kb.kb_id])
    filters = QueryFilters(doc_versions=doc_versions)

    old_hits = _texts(retrieve("alpha 唯一标识", ctx, filters))
    new_hits = _texts(retrieve("beta 唯一标识", ctx, filters))

    # active 是 v2：alpha（旧版专属内容）不应再被召回
    # 版本边界断言：alpha 只存在于 v1，active=v2 后不应再被召回。
    # 注意：old_hits 里出现 beta 是正常的——两版共享标题、语义相近。
    assert all("alpha 唯一标识" not in text for text in old_hits), old_hits
    assert any("beta" in text for text in new_hits), "新版查询未命中"
    assert all("alpha 唯一标识" not in text for text in new_hits), "新版查询不应命中旧版内容"


def test_legacy_documents_survive_version_filter(org) -> None:
    """没有 parse_state 的 legacy 文档按 version=1 兜底，不被过滤掉。"""
    session, kb, user = org
    doc, _, _, _ = _ingest(session, kb, user, "legacy.docx", "legacy 独有句子 gamma。", engine="legacy")

    doc_versions = active_versions_for_kbs(session, [kb.kb_id])
    assert doc_versions.get(doc.doc_id) == 1

    ctx = UserContext(tenant_id=kb.tenant_id, kb_ids=[kb.kb_id])
    filters = QueryFilters(doc_versions=doc_versions)
    print("DBG expr=", build_expr(ctx, filters))
    result = retrieve("gamma 独有句子", ctx, filters)
    hits = _texts(result)

    assert any("gamma" in text for text in hits)


# ---------- 语义缓存版本隔离 ----------


def test_cache_isolated_by_version_signature(org) -> None:
    session, kb, user = org
    doc, _, _, _ = _ingest(session, kb, user, "cache.docx", "缓存版本隔离测试。")
    sig_v1 = version_signature({doc.doc_id: 1})
    sig_v2 = version_signature({doc.doc_id: 2})

    try:
        cache_store("退款标准是什么", "答案属于 v1", [kb.kb_id], sig_v1)

        hit_v1 = cache_lookup("退款标准是什么", [kb.kb_id], sig_v1)
        assert hit_v1 is not None and hit_v1.answer == "答案属于 v1"

        hit_v2 = cache_lookup("退款标准是什么", [kb.kb_id], sig_v2)
        assert hit_v2 is None, "版本切换后不得命中旧答案"
    finally:
        drop_cache([kb.kb_id], sig_v1)


def test_cache_drop_on_delete(org) -> None:
    session, kb, user = org
    doc, _, _, _ = _ingest(session, kb, user, "drop.docx", "删除后缓存应清空。")
    sig = version_signature(active_versions_for_kbs(session, [kb.kb_id]))

    try:
        cache_store("任意问题", "任意答案", [kb.kb_id], sig)
        knowledge.delete_document(session, doc.doc_id, user.id)
        assert cache_lookup("任意问题", [kb.kb_id], sig) is None
    finally:
        drop_cache([kb.kb_id])


# ---------- 删除清理 ----------


def test_delete_document_purges_parse_artifacts(org) -> None:
    session, kb, user = org
    doc, _, _, _ = _ingest(session, kb, user, "purge.docx", "删除清理测试。")
    assert load_active_version(session, doc.doc_id) == 1
    assert (
        session.scalar(
            select(func.count())
            .select_from(DocumentBlockRow)
            .where(DocumentBlockRow.doc_id == doc.doc_id)
        )
        > 0
    )

    knowledge.delete_document(session, doc.doc_id, user.id)

    assert session.get(DocumentParseStateRow, doc.doc_id) is None
    for model in (DocumentBlockRow, DocumentTableRow, DocumentImageRow):
        assert (
            session.scalar(
                select(func.count()).select_from(model).where(model.doc_id == doc.doc_id)
            )
            == 0
        )
    assert session.scalar(
        select(func.count()).select_from(DocumentChunk).where(DocumentChunk.doc_id == doc.doc_id)
    ) == 0


# ---------- 旧版本清理 ----------


def test_retire_older_versions_keeps_only_active(org) -> None:
    session, kb, user = org
    doc, _, _, _ = _ingest(session, kb, user, "retire.docx", "第一版内容 retire。")
    doc2, _, _, _ = _ingest(session, kb, user, "retire.docx", "第二版内容 retire。")
    active = load_active_version(session, doc.doc_id)
    assert active == 2
    expected_active = doc2.child_count

    before = len(MilvusIndexer().existing_hashes(doc.doc_id))
    cleanup = MilvusIndexer()
    try:
        retire_older_versions(cleanup, doc.doc_id, keep_version=active)
    finally:
        cleanup.close()

    after = len(MilvusIndexer().existing_hashes(doc.doc_id))
    assert before > after, "清理前后数量未变化"
    # existing_hashes 按 content_hash 去重，跨版本相同文本会合并；只断言
    # "清理后剩余条数不超过 active 版本的 child 数"
    assert after <= expected_active, f"清理后仍有旧版本向量：{after} > {expected_active}"
