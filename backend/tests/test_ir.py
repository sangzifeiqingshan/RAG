"""Document IR 单元测试：结构、校验规则、序列化、老解析结果兼容。"""

from __future__ import annotations

import pytest
from app.schemas.document import ParsedBlock, ParseResult
from app.services.ingest.ir import (
    BBox,
    DocumentBlock,
    DocumentIR,
    ImageBlock,
    IRValidationError,
    TableBlock,
    TableCell,
    assert_valid,
    from_dict,
    from_parse_result,
    make_block_id,
    to_dict,
    to_json,
    validate,
)


def make_ir(**overrides) -> DocumentIR:
    ir = DocumentIR(
        document_id="doc_1",
        filename="a.pdf",
        file_type="pdf",
        page_count=2,
        parser_name="pdf_layout",
        parser_version="2.0.0",
    )
    for key, value in overrides.items():
        setattr(ir, key, value)
    return ir


def make_block(block_id: str, **overrides) -> DocumentBlock:
    block = DocumentBlock(block_id=block_id, document_id="doc_1", page_no=1, text="内容")
    for key, value in overrides.items():
        setattr(block, key, value)
    return block


# ---------- schema ----------


def test_make_block_id_uses_page_and_type_initial() -> None:
    assert make_block_id("d1", 3, "title", 1) == "d1:p3:h1"
    assert make_block_id("d1", 3, "table", 2) == "d1:p3:t2"
    assert make_block_id("d1", None, "paragraph", 1) == "d1:px:p1"


def test_block_id_distinguishes_title_and_table() -> None:
    title = make_block_id("d", 1, "title", 1)
    table = make_block_id("d", 1, "table", 1)
    assert title != table


def test_bbox_rejects_reversed_or_out_of_page() -> None:
    assert BBox(0, 0, 10, 10).is_valid()
    assert not BBox(10, 0, 0, 10).is_valid()
    assert not BBox(0, 0, 120, 10, page_width=100).is_valid()
    assert BBox(0, 0, 100, 10, page_width=100).is_valid()


# ---------- validator ----------


def test_valid_ir_passes() -> None:
    table = TableBlock(
        table_id="doc_1:p1:t1",
        page_no=1,
        rows=[["a", "b"]],
        cells=[TableCell(0, 0, "a"), TableCell(0, 1, "b")],
        structure_confidence=0.9,
    )
    blocks = [
        make_block("doc_1:p1:h1", block_type="title", text="第一章"),
        make_block("doc_1:p1:t1", block_type="table", text="a | b", metadata={"table": table}),
    ]
    result = validate(make_ir(blocks=blocks))
    assert result.ok, result.errors


def test_duplicate_block_id_is_error() -> None:
    blocks = [make_block("doc_1:p1:p1"), make_block("doc_1:p1:p1")]
    result = validate(make_ir(blocks=blocks))
    assert not result.ok
    assert any("R1" in item for item in result.errors)


def test_unknown_block_type_is_error() -> None:
    blocks = [make_block("doc_1:p1:p1", block_type="weird")]
    result = validate(make_ir(blocks=blocks))
    assert not result.ok
    assert any("R2" in item for item in result.errors)


def test_table_without_cells_is_error() -> None:
    table = TableBlock(table_id="t1", page_no=1, rows=[["a"]])
    blocks = [make_block("doc_1:p1:t1", block_type="table", metadata={"table": table})]
    result = validate(make_ir(blocks=blocks))
    assert not result.ok
    assert any("cells 为空" in item for item in result.errors)


def test_table_cells_must_cover_all_rows() -> None:
    table = TableBlock(
        table_id="t1",
        page_no=1,
        rows=[["a", "b"]],
        cells=[TableCell(0, 0, "a")],
    )
    blocks = [make_block("doc_1:p1:t1", block_type="table", metadata={"table": table})]
    result = validate(make_ir(blocks=blocks))
    assert not result.ok
    assert any("未被 cells 覆盖" in item for item in result.errors)


def test_merged_cell_covers_grid() -> None:
    table = TableBlock(
        table_id="t1",
        page_no=1,
        rows=[["合并", ""]],
        cells=[TableCell(0, 0, "合并", col_span=2)],
    )
    blocks = [make_block("doc_1:p1:t1", block_type="table", metadata={"table": table})]
    assert validate(make_ir(blocks=blocks)).ok


def test_image_without_path_is_error_but_partial_only_warns() -> None:
    ok_image = ImageBlock(image_id="i1", image_path="", image_hash="h", extraction_status="ok")
    blocks = [make_block("doc_1:p1:i1", block_type="image", metadata={"image": ok_image})]
    assert not validate(make_ir(blocks=blocks)).ok

    partial = ImageBlock(image_id="i2", image_path="", image_hash="h", extraction_status="partial")
    blocks = [make_block("doc_1:p1:i2", block_type="image", metadata={"image": partial})]
    result = validate(make_ir(blocks=blocks))
    assert result.ok
    assert any("未落盘" in item for item in result.warnings)


def test_missing_page_requires_reason() -> None:
    block = make_block("doc_1:px:p1", page_no=None)
    assert not validate(make_ir(blocks=[block])).ok

    block.source_location = {"page_reason": "no_real_pagination"}
    assert validate(make_ir(blocks=[block])).ok


def test_reading_order_duplicated_in_same_page() -> None:
    blocks = [make_block("doc_1:p1:p1", reading_order=1), make_block("doc_1:p1:p2", reading_order=1)]
    result = validate(make_ir(blocks=blocks))
    assert not result.ok
    assert any("R7" in item for item in result.errors)


def test_section_path_rejects_blank_and_repeat() -> None:
    blank = make_block("doc_1:p1:p1", section_path=["第一章", " "])
    assert not validate(make_ir(blocks=[blank])).ok

    repeat = make_block("doc_1:p1:p2", section_path=["第一章", "第一章"], reading_order=2)
    assert not validate(make_ir(blocks=[repeat])).ok


def test_derived_text_must_not_leak_into_text() -> None:
    image = ImageBlock(image_id="i1", image_path="x.png", image_hash="h")
    block = make_block("doc_1:p1:i1", block_type="image", text="【图片描述】流程图", metadata={"image": image})
    result = validate(make_ir(blocks=[block]))
    assert not result.ok
    assert any("R9" in item for item in result.errors)


def test_unsupported_ir_version_is_error() -> None:
    result = validate(make_ir(ir_version="9.9.9"))
    assert not result.ok
    assert any("R10" in item for item in result.errors)


def test_assert_valid_raises() -> None:
    with pytest.raises(IRValidationError):
        assert_valid(make_ir(blocks=[make_block("dup"), make_block("dup")]))


# ---------- serializer ----------


def test_serializer_roundtrip_keeps_nested_structures() -> None:
    table = TableBlock(
        table_id="doc_1:p1:t1",
        page_no=1,
        headers=[["h1", "h2"]],
        rows=[["a", "b"]],
        cells=[TableCell(0, 0, "a"), TableCell(0, 1, "b")],
        merged_cells=[{"row": 0, "col": 0, "row_span": 1, "col_span": 1}],
        bbox=BBox(1, 2, 3, 4, page_width=100, page_height=200),
        structure_confidence=0.8,
    )
    image = ImageBlock(
        image_id="i1",
        image_path="img/1.png",
        image_hash="abc",
        ocr_text="文字",
        vision_description="流程图",
        vision_model="qwen3-vl-plus",
    )
    ir = make_ir(
        blocks=[
            make_block("doc_1:p1:t1", block_type="table", metadata={"table": table}),
            make_block("doc_1:p1:i1", block_type="image", metadata={"image": image}),
        ]
    )

    restored = from_dict(to_dict(ir))
    assert to_dict(restored) == to_dict(ir)

    restored_table = restored.blocks[0].table
    assert restored_table is not None
    assert restored_table.cells[1].text == "b"
    assert restored_table.bbox is not None and restored_table.bbox.page_width == 100

    restored_image = restored.blocks[1].image
    assert restored_image is not None
    assert restored_image.vision_description == "流程图"


def test_to_json_is_utf8_and_parsable() -> None:
    raw = to_json(make_ir(blocks=[make_block("doc_1:p1:p1", text="中文内容")]))
    assert "中文内容" in raw
    assert from_dict(__import__("json").loads(raw)).blocks[0].text == "中文内容"


# ---------- compat ----------


def test_compat_keeps_real_page_for_pdf() -> None:
    parsed = ParseResult(blocks=[ParsedBlock(text="第一页", page_no=1), ParsedBlock(text="第二页", page_no=2)], page_count=2)
    ir = from_parse_result(parsed, document_id="d1", file_type="pdf")

    assert [block.page_no for block in ir.blocks] == [1, 2]
    assert all("page_reason" not in block.source_location for block in ir.blocks)
    assert ir.blocks[0].block_id == "d1:p1:p1"


def test_compat_marks_docx_page_as_unknown_with_reason() -> None:
    parsed = ParseResult(blocks=[ParsedBlock(text="段落", page_no=1)], page_count=1)
    ir = from_parse_result(parsed, document_id="d2", file_type="docx")

    assert ir.blocks[0].page_no is None
    assert ir.blocks[0].source_location["page_reason"] == "no_real_pagination"
    assert ir.blocks[0].block_id.startswith("d2:px:")
    assert validate(ir).ok


def test_compat_builds_section_path_from_markdown_levels() -> None:
    parsed = ParseResult(
        blocks=[
            ParsedBlock(text="总则", block_type="title", level=1, page_no=1),
            ParsedBlock(text="住宿标准", block_type="title", level=2, page_no=2),
            ParsedBlock(text="正文内容", page_no=3),
        ],
        page_count=3,
    )
    ir = from_parse_result(parsed, document_id="d3", file_type="md")
    body = ir.blocks[-1]

    assert body.section_path == ["总则", "住宿标准"]
    assert ir.blocks[1].section_path == ["总则"]


def test_compat_stores_image_and_computes_hash(tmp_path) -> None:
    stored: list[bytes] = []

    def sink(data: bytes, suffix: str) -> str:
        stored.append(data)
        path = tmp_path / f"img.{suffix}"
        path.write_bytes(data)
        return str(path)

    payload = b"x" * 2048
    parsed = ParseResult(
        blocks=[ParsedBlock(text="", block_type="image", image_bytes=payload, image_suffix="png")],
        page_count=1,
    )
    ir = from_parse_result(parsed, document_id="d4", file_type="pdf", image_sink=sink)
    image = ir.blocks[0].image

    assert image is not None
    assert image.image_hash and image.image_hash == __import__("hashlib").sha256(payload).hexdigest()
    assert image.image_path.endswith("img.png")
    assert stored == [payload]
    assert validate(ir, verify_image_files=True).ok


def test_compat_without_sink_marks_image_partial() -> None:
    parsed = ParseResult(
        blocks=[ParsedBlock(text="", block_type="image", image_bytes=b"y" * 2048, image_suffix="jpg")],
        page_count=1,
    )
    ir = from_parse_result(parsed, document_id="d5", file_type="pdf")
    image = ir.blocks[0].image

    assert image is not None
    assert image.image_path == ""
    assert image.extraction_status == "partial"
    assert any("未落盘" in item for item in ir.warnings)
    result = validate(ir)
    assert result.ok


def test_compat_restores_markdown_table_structure() -> None:
    markdown = "| 职级 | 标准 |\n| --- | --- |\n| 员工 | 300元 |"
    parsed = ParseResult(blocks=[ParsedBlock(text=markdown, block_type="table", page_no=1)], page_count=1)
    ir = from_parse_result(parsed, document_id="d6", file_type="pdf")
    table = ir.blocks[0].table

    assert table is not None
    assert table.headers == [["职级", "标准"]]
    assert table.rows == [["员工", "300元"]]
    assert len(table.cells) == 4
    assert table.structure_confidence == 0.5
    assert validate(ir).ok


def test_compat_reading_order_unique_across_types() -> None:
    parsed = ParseResult(
        blocks=[
            ParsedBlock(text="标题", block_type="title", level=1, page_no=1),
            ParsedBlock(text="正文", page_no=1),
        ],
        page_count=1,
    )
    ir = from_parse_result(parsed, document_id="d7", file_type="pdf")
    orders = [block.reading_order for block in ir.blocks]

    assert orders == [1, 2]
    assert validate(ir).ok
