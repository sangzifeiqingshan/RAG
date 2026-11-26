"""P0 测试：V2 引擎真实接入（MySQL + Milvus 都是真的）。

这些用例不用 SQLite、不用假向量库：
- MySQL：conftest 的测试库；
- Milvus：真实集合（写入后按 doc_id 查回）；
- Embedding：真实 bge-m3（本地模型，首次加载较慢）。

只对"失败注入"用替身 indexer（模拟少写），这也是唯一必须用替身的场景。
"""

from __future__ import annotations

import io

import pytest
from app.models.document import ParentChunk
from app.models.kb import Document, DocumentChunk, KnowledgeBase
from app.models.parsing import DocumentBlockRow, DocumentParseStateRow
from app.models.user import User
from app.services import knowledge
from app.services.ingest.indexer import MilvusIndexer
from app.services.ingest.persist import load_active_version
from sqlalchemy import func, select


def build_docx_bytes(*, second_paragraph: str = "本制度适用于全体员工。") -> bytes:
    from docx import Document as Docx

    doc = Docx()
    doc.add_heading("差旅管理制度", level=1)
    doc.add_paragraph(second_paragraph)
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "职级"
    table.cell(0, 1).text = "标准"
    table.cell(1, 0).text = "员工"
    table.cell(1, 1).text = "300元"
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def build_pdf_bytes() -> bytes:
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 120), "Travel Policy", fontsize=18)
    page.insert_text((72, 160), "All employees must follow this policy.", fontsize=10)
    payload = doc.tobytes()
    doc.close()
    return payload


@pytest.fixture()
def org(db_session):
    import uuid

    tag = uuid.uuid4().hex[:8]
    user = User(username=f"p0_{tag}", password_hash="x", is_active=True)
    db_session.add(user)
    db_session.commit()
    kb = KnowledgeBase(kb_id=f"kb_{tag}", name="P0库", owner_id=user.id)
    db_session.add(kb)
    db_session.commit()
    return db_session, kb, user


def _milvus_doc_count(doc_id: str) -> int:
    indexer = MilvusIndexer()
    try:
        return len(indexer.existing_hashes(doc_id))
    finally:
        indexer.close()


def test_layout_engine_end_to_end_writes_everything(org) -> None:
    session, kb, user = org
    payload = build_docx_bytes()

    doc, written, deleted, warnings = knowledge.ingest_document(
        session,
        kb,
        user.id,
        "policy.docx",
        payload,
        chunk_size=300,
        chunk_overlap=60,
        retrieval_mode="hybrid",
        engine="layout",
    )

    # 1) 文档主记录
    assert doc.status == "parsed"
    assert doc.child_count > 0
    assert doc.parent_count > 0

    # 2) 结构表（真实 MySQL）
    blocks = session.scalar(
        select(func.count()).select_from(DocumentBlockRow).where(DocumentBlockRow.doc_id == doc.doc_id)
    )
    assert blocks > 0, "document_blocks 未写入"

    # 3) 版本激活
    assert load_active_version(session, doc.doc_id) == 1
    state = session.get(DocumentParseStateRow, doc.doc_id)
    assert state is not None and state.parser_name == "docx_layout"

    # 4) 子块镜像
    mirror = session.scalar(
        select(func.count()).select_from(DocumentChunk).where(DocumentChunk.doc_id == doc.doc_id)
    )
    assert mirror == doc.child_count

    # 5) 父块
    parents = session.scalar(
        select(func.count()).select_from(ParentChunk).where(ParentChunk.doc_id == doc.doc_id)
    )
    assert parents == doc.parent_count

    # 6) Milvus 真实写入数
    assert written == doc.child_count
    assert _milvus_doc_count(doc.doc_id) == written


def test_layout_engine_skips_when_content_unchanged(org) -> None:
    session, kb, user = org
    payload = build_docx_bytes()

    first, first_written, _, _ = knowledge.ingest_document(
        session, kb, user.id, "same.docx", payload, 300, 60, "hybrid", engine="layout"
    )
    second, second_written, _, warnings = knowledge.ingest_document(
        session, kb, user.id, "same.docx", payload, 300, 60, "hybrid", engine="layout"
    )

    assert first_written > 0
    assert second_written == 0
    assert second.doc_id == first.doc_id
    assert load_active_version(session, first.doc_id) == 1
    assert any("未创建新版本" in item for item in warnings)


def test_layout_engine_creates_new_version_and_keeps_old(org) -> None:
    session, kb, user = org
    doc_id_holder = {}

    doc1, _, _, _ = knowledge.ingest_document(
        session, kb, user.id, "ver.docx", build_docx_bytes(), 300, 60, "hybrid", engine="layout"
    )
    doc_id_holder["id"] = doc1.doc_id
    v1_blocks = session.scalar(
        select(func.count())
        .select_from(DocumentBlockRow)
        .where(DocumentBlockRow.doc_id == doc1.doc_id, DocumentBlockRow.version == 1)
    )

    doc2, written2, _, _ = knowledge.ingest_document(
        session,
        kb,
        user.id,
        "ver.docx",
        build_docx_bytes(second_paragraph="本制度适用于全体员工与实习生。"),
        300,
        60,
        "hybrid",
        engine="layout",
    )

    assert doc2.doc_id == doc1.doc_id
    assert load_active_version(session, doc1.doc_id) == 2
    assert written2 > 0

    v1_after = session.scalar(
        select(func.count())
        .select_from(DocumentBlockRow)
        .where(DocumentBlockRow.doc_id == doc1.doc_id, DocumentBlockRow.version == 1)
    )
    v2_blocks = session.scalar(
        select(func.count())
        .select_from(DocumentBlockRow)
        .where(DocumentBlockRow.doc_id == doc1.doc_id, DocumentBlockRow.version == 2)
    )
    assert v1_after == v1_blocks, "旧版本结构被覆盖"
    assert v1_after > 0 and v2_blocks > 0

    # 父块同样按版本共存
    v1_parents = session.scalar(
        select(func.count())
        .select_from(ParentChunk)
        .where(ParentChunk.doc_id == doc1.doc_id, ParentChunk.version == 1)
    )
    v2_parents = session.scalar(
        select(func.count())
        .select_from(ParentChunk)
        .where(ParentChunk.doc_id == doc1.doc_id, ParentChunk.version == 2)
    )
    assert v1_parents > 0 and v2_parents > 0


def test_vector_shortfall_blocks_activation(org) -> None:
    """indexer 少写 → 抛错、回滚、不激活（真实 MySQL 检查状态）。"""
    session, kb, user = org

    class ShortWriteIndexer(MilvusIndexer):
        def upsert_chunks(self, chunks, vectors, **kwargs) -> int:  # noqa: ANN001
            return 0  # 假装一条都没写

    with pytest.raises(knowledge.KnowledgeError) as excinfo:
        knowledge.ingest_document(
            session,
            kb,
            user.id,
            "bad.docx",
            build_docx_bytes(),
            300,
            60,
            "hybrid",
            engine="layout",
            indexer=ShortWriteIndexer(),
        )

    assert "拒绝激活" in str(excinfo.value) or "入库失败" in str(excinfo.value)

    doc = session.get(Document, knowledge._doc_id_for(kb.kb_id, "bad.docx"))
    assert doc is None or doc.status != "parsed"
    assert session.get(DocumentParseStateRow, knowledge._doc_id_for(kb.kb_id, "bad.docx")) is None
    assert (
        session.scalar(
            select(func.count())
            .select_from(DocumentBlockRow)
            .where(DocumentBlockRow.doc_id == knowledge._doc_id_for(kb.kb_id, "bad.docx"))
        )
        == 0
    )


def test_failed_new_version_keeps_old_version_retrievable(org) -> None:
    session, kb, user = org
    doc, _, _, _ = knowledge.ingest_document(
        session, kb, user.id, "keep.docx", build_docx_bytes(), 300, 60, "hybrid", engine="layout"
    )
    assert load_active_version(session, doc.doc_id) == 1
    v1_vectors = _milvus_doc_count(doc.doc_id)

    class ExplodingIndexer(MilvusIndexer):
        def upsert_chunks(self, chunks, vectors, **kwargs) -> int:  # noqa: ANN001
            raise RuntimeError("模拟向量库写入失败")

    with pytest.raises(knowledge.KnowledgeError):
        knowledge.ingest_document(
            session,
            kb,
            user.id,
            "keep.docx",
            build_docx_bytes(second_paragraph="改了一句话。"),
            300,
            60,
            "hybrid",
            engine="layout",
            indexer=ExplodingIndexer(),
        )

    # 旧版本仍然激活且向量还在
    assert load_active_version(session, doc.doc_id) == 1
    assert _milvus_doc_count(doc.doc_id) == v1_vectors


def test_legacy_engine_still_works(org) -> None:
    session, kb, user = org
    doc, written, _, _ = knowledge.ingest_document(
        session, kb, user.id, "legacy.docx", build_docx_bytes(), 300, 60, "hybrid", engine="legacy"
    )

    assert doc.status == "parsed"
    assert written > 0
    # legacy 路径不写结构表、不激活版本（保持原行为）
    assert load_active_version(session, doc.doc_id) is None
    assert (
        session.scalar(
            select(func.count())
            .select_from(DocumentBlockRow)
            .where(DocumentBlockRow.doc_id == doc.doc_id)
        )
        == 0
    )


def test_layout_engine_handles_pdf(org) -> None:
    session, kb, user = org
    doc, written, _, _ = knowledge.ingest_document(
        session, kb, user.id, "policy.pdf", build_pdf_bytes(), 300, 60, "hybrid", engine="layout"
    )

    assert written > 0
    assert doc.page_count >= 1
    titles = session.scalars(
        select(DocumentBlockRow).where(
            DocumentBlockRow.doc_id == doc.doc_id, DocumentBlockRow.block_type == "title"
        )
    ).all()
    assert titles, "PDF 标题块未落库"
