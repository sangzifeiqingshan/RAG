"""B8 测试：结构感知分块 + 索引行扩展 + 版本激活策略。"""

from __future__ import annotations

from app.schemas.document import Chunk
from app.services.ingest.indexer import build_row
from app.services.ingest.ir import (
    DocumentBlock,
    DocumentIR,
    ImageBlock,
    TableBlock,
    TableCell,
)
from app.services.ingest.structure_splitter import split_ir
from app.services.ingest.versioning import check_activation, next_version, plan_shadow


def make_ir(blocks: list[DocumentBlock], *, doc_id: str = "doc1") -> DocumentIR:
    return DocumentIR(
        document_id=doc_id,
        filename="x.pdf",
        file_type="pdf",
        page_count=1,
        parser_name="pdf_layout",
        parser_version="2.0.0",
        blocks=blocks,
    )


def para(block_id: str, text: str, *, order: int = 1, section=None) -> DocumentBlock:
    return DocumentBlock(
        block_id=block_id,
        document_id="doc1",
        page_no=1,
        block_type="paragraph",
        text=text,
        reading_order=order,
        section_path=section or [],
    )


def build_table(rows: int = 30) -> TableBlock:
    body = [[f"员工{i}", f"{300 + i}元", "部门审批"] for i in range(rows)]
    all_rows = [["职级", "住宿标准", "审批要求"], *body]
    cells = [
        TableCell(row=r, col=c, text=value, is_header=r == 0)
        for r, row in enumerate(all_rows)
        for c, value in enumerate(row)
    ]
    return TableBlock(
        table_id="tbl1",
        page_no=1,
        caption="差旅住宿标准",
        headers=[["职级", "住宿标准", "审批要求"]],
        rows=body,
        cells=cells,
        structure_confidence=0.9,
    )


# ---------- 表格 ----------


def test_table_never_split_across_parents_and_header_repeated() -> None:
    table = build_table(rows=30)
    block = DocumentBlock(
        block_id="doc1:p1:t1",
        document_id="doc1",
        page_no=1,
        block_type="table",
        text="...",
        reading_order=1,
        section_path=["差旅制度"],
        metadata={"table": table},
    )
    chunks = split_ir(make_ir([block]))

    parents = [c for c in chunks if c.chunk_type == "parent"]
    children = [c for c in chunks if c.chunk_type == "child"]

    assert len(parents) == 1
    assert children
    assert all(child.parent_id == parents[0].chunk_id for child in children)
    # 每个 child 都要带表头（否则切片后失去列含义）
    assert all("表头：" in child.text for child in children)
    assert all(child.table_id == "tbl1" for child in chunks)
    # 30 行按 12 行一组 → 3 个 child
    assert len(children) == 3


def test_table_child_ids_are_stable_and_unique() -> None:
    table = build_table(rows=5)
    block = DocumentBlock(
        block_id="doc1:p1:t1",
        document_id="doc1",
        page_no=1,
        block_type="table",
        text="",
        reading_order=1,
        metadata={"table": table},
    )
    ids = [c.chunk_id for c in split_ir(make_ir([block]))]
    assert len(ids) == len(set(ids))


# ---------- 文本与标题 ----------


def test_title_is_prefixed_to_following_paragraphs() -> None:
    title = DocumentBlock(
        block_id="doc1:p1:h1",
        document_id="doc1",
        page_no=1,
        block_type="title",
        text="第一章 总则",
        reading_order=1,
    )
    body = para("doc1:p1:p1", "这是正文内容，用于测试标题前缀。", order=2, section=["第一章 总则"])

    chunks = split_ir(make_ir([title, body]))

    title_chunks = [c for c in chunks if c.block_type == "title"]
    assert title_chunks and title_chunks[0].text == "第一章 总则"

    paragraph_parents = [
        c for c in chunks if c.block_type == "paragraph" and c.chunk_type == "parent"
    ]
    assert paragraph_parents
    assert paragraph_parents[0].text.startswith("第一章 总则")
    assert paragraph_parents[0].section_path == ["第一章 总则"]
    assert paragraph_parents[0].block_ids == ["doc1:p1:p1"]


def test_header_footer_are_not_indexed() -> None:
    header = DocumentBlock(
        block_id="doc1:p1:hd1",
        document_id="doc1",
        page_no=1,
        block_type="header",
        text="XX 公司机密",
        reading_order=0,
    )
    body = para("doc1:p1:p1", "正文内容。")
    chunks = split_ir(make_ir([header, body]))

    assert all("XX 公司机密" not in chunk.text for chunk in chunks)


# ---------- 图片 ----------


def test_image_chunk_uses_vision_and_section() -> None:
    image = ImageBlock(
        image_id="img1",
        image_path="data/images/aa/img1.png",
        image_hash="hh",
        page_no=1,
        vision_description="三步审批流程图：申请 → 审批 → 退款",
        ocr_text="申请 审批 退款",
        vision_model="qwen3-vl-plus",
    )
    block = DocumentBlock(
        block_id="doc1:p1:i1",
        document_id="doc1",
        page_no=1,
        block_type="image",
        text="",
        reading_order=2,
        section_path=["退款流程"],
        metadata={"image": image},
    )
    chunks = split_ir(make_ir([block]))

    assert chunks
    assert all(chunk.image_id == "img1" for chunk in chunks)
    parent = next(c for c in chunks if c.chunk_type == "parent")
    assert "退款流程" in parent.text
    assert "三步审批流程图" in parent.text
    assert "申请 审批 退款" in parent.text


def test_image_without_any_text_produces_no_chunk() -> None:
    image = ImageBlock(image_id="img2", image_path="x.png", image_hash="h")
    block = DocumentBlock(
        block_id="doc1:p1:i2",
        document_id="doc1",
        page_no=1,
        block_type="image",
        text="",
        reading_order=1,
        metadata={"image": image},
    )
    assert split_ir(make_ir([block])) == []


# ---------- 索引行 ----------


def test_build_row_adds_extra_fields_without_overriding_core() -> None:
    chunk = Chunk(
        chunk_id="c1",
        doc_id="d1",
        chunk_type="child",
        text="内容",
        page_no=1,
        char_start=0,
        char_end=2,
        token_count=2,
    )
    row = build_row(
        chunk,
        vector={"dense": [0.1], "sparse": {"1": 0.2}},
        digest="hash",
        kb_id="kb1",
        tenant_id="t1",
        dept="edu",
        level="internal",
        version=2,
        doc_type="pdf",
        extra={"block_type": "table", "chunk_id": "企图覆盖", "section_path": "A > B"},
    )

    assert row["chunk_id"] == "c1"  # 核心字段不可被覆盖
    assert row["block_type"] == "table"
    assert row["section_path"] == "A > B"
    assert row["version"] == 2
    assert row["parent_id"] == ""


# ---------- 版本 ----------


def test_next_version_progression() -> None:
    assert next_version(None) == 1
    assert next_version(0) == 1
    assert next_version(1) == 2
    assert next_version(7) == 8


def test_activation_requires_matching_counts_and_sample_hit() -> None:
    ok = check_activation(expected_chunks=10, actual_vectors=10, sample_hit=True)
    assert ok.ok

    mismatch = check_activation(expected_chunks=10, actual_vectors=9)
    assert not mismatch.ok
    assert any("不匹配" in reason for reason in mismatch.reasons)

    no_hit = check_activation(expected_chunks=10, actual_vectors=10, sample_hit=False)
    assert not no_hit.ok

    empty = check_activation(expected_chunks=0, actual_vectors=0)
    assert not empty.ok


def test_shadow_plan_keeps_old_version_by_default() -> None:
    plan = plan_shadow("d1", 2)
    assert plan.to_version == 3
    assert plan.keep_old is True
    assert "version=3" in plan.note
