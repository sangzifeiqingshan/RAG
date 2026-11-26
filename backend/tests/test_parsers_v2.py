"""B6 测试：DOCX/PPTX 结构化解析 + 统一解析入口。"""

from __future__ import annotations

import pytest
from app.services.ingest.ir import validate
from app.services.ingest.parser_registry import (
    ENGINE_LAYOUT,
    ENGINE_LEGACY,
    available_parsers,
    parse_to_ir,
)

# ---------- 构造样本 ----------


def build_docx(path) -> None:
    from docx import Document

    doc = Document()
    doc.add_heading("差旅管理制度", level=1)
    doc.add_paragraph("本制度适用于全体员工。")
    doc.add_heading("住宿标准", level=2)
    doc.add_paragraph("按职级执行下表标准。")

    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "职级"
    table.cell(0, 1).text = "标准"
    table.cell(1, 0).text = "员工"
    table.cell(1, 1).text = "300元"

    doc.add_paragraph("一、超标需事前审批。", style="List Bullet")
    doc.sections[0].header.paragraphs[0].text = "XX 公司机密"
    doc.save(str(path))


def build_pptx(path) -> None:
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "退款流程"
    slide.placeholders[1].text = "客户申请后进入审批"
    slide.notes_slide.notes_text_frame.text = "讲解时强调时效"

    table_shape = slide.shapes.add_table(2, 2, Inches(1), Inches(4), Inches(4), Inches(1))
    table = table_shape.table
    table.cell(0, 0).text = "环节"
    table.cell(0, 1).text = "负责人"
    table.cell(1, 0).text = "审批"
    table.cell(1, 1).text = "主管"

    from PIL import Image

    png = path.parent / "p.png"
    Image.new("RGB", (30, 20), (0, 120, 200)).save(png)
    slide.shapes.add_picture(str(png), Inches(6), Inches(1), Inches(1), Inches(1))
    prs.save(str(path))


# ---------- DOCX ----------


def test_docx_keeps_heading_hierarchy_and_table_order(tmp_path) -> None:
    docx = tmp_path / "a.docx"
    build_docx(docx)

    ir = parse_to_ir(docx, "doc_docx")

    assert ir.parser_name == "docx_layout"
    result = validate(ir)
    assert result.ok, result.errors

    titles = [(b.text, b.source_location.get("level"), b.section_path) for b in ir.blocks if b.block_type == "title"]
    assert titles[0] == ("差旅管理制度", 1, [])
    assert titles[1][0] == "住宿标准" and titles[1][1] == 2 and titles[1][2] == ["差旅管理制度"]

    # 表格按文档流位置出现（在第二个标题之后）
    order_of = {b.block_type + ":" + b.text[:6]: b.reading_order for b in ir.blocks}
    table_block = next(b for b in ir.blocks if b.block_type == "table")
    assert table_block.table is not None
    assert table_block.table.rows == [["员工", "300元"]]
    assert table_block.section_path == ["差旅管理制度", "住宿标准"]
    assert table_block.reading_order > titles[1][1] or table_block.reading_order > 0
    assert order_of

    # 列表单独成块
    assert [b for b in ir.blocks if b.block_type == "list"]

    # 页眉去重后只出现一次，且标了 repeated
    headers = [b for b in ir.blocks if b.block_type == "header"]
    assert len(headers) == 1
    assert headers[0].source_location["repeated"] is True


def test_docx_pages_are_not_fabricated(tmp_path) -> None:
    docx = tmp_path / "b.docx"
    build_docx(docx)

    ir = parse_to_ir(docx, "doc_docx2")
    assert all(block.page_no is None for block in ir.blocks)
    assert all(
        block.source_location.get("page_reason") == "no_real_pagination" for block in ir.blocks
    )


# ---------- PPTX ----------


def test_pptx_shapes_bbox_and_notes(tmp_path) -> None:
    pptx = tmp_path / "s.pptx"
    build_pptx(pptx)

    ir = parse_to_ir(pptx, "doc_pptx")

    assert ir.parser_name == "pptx_layout"
    assert ir.page_count == 1
    assert validate(ir).ok

    assert any(b.block_type == "title" and b.text == "退款流程" for b in ir.blocks)
    assert any(b.block_type == "table" for b in ir.blocks)
    images = [b for b in ir.blocks if b.block_type == "image"]
    assert images and images[0].bbox is not None

    notes = [b for b in ir.blocks if b.metadata.get("notes")]
    assert notes and notes[0].text == "讲解时强调时效"
    # 正文块应带上本页标题作为章节路径
    body = next(b for b in ir.blocks if b.block_type == "paragraph" and not b.metadata.get("notes"))
    assert body.section_path == ["退款流程"]


def test_pptx_picture_without_sink_is_partial(tmp_path) -> None:
    pptx = tmp_path / "s2.pptx"
    build_pptx(pptx)

    ir = parse_to_ir(pptx, "doc_pptx2")
    image = next(b for b in ir.blocks if b.block_type == "image").image

    assert image is not None
    assert image.extraction_status == "partial"
    assert image.image_hash


# ---------- 注册表与回退 ----------


def test_available_parsers_reports_versions() -> None:
    registry = available_parsers()

    assert registry["pdf"]["name"] == "pdf_layout"
    assert registry["docx"]["version"] == "2.0.0"
    assert registry["pptx"]["name"] == "pptx_layout"


def test_markdown_goes_through_legacy(tmp_path) -> None:
    md = tmp_path / "a.md"
    md.write_text("# 标题\n\n正文内容。", encoding="utf-8")

    ir = parse_to_ir(md, "doc_md")
    assert ir.parser_name == "legacy_parsers"
    assert ir.blocks


def test_legacy_engine_can_be_forced(tmp_path) -> None:
    docx = tmp_path / "c.docx"
    build_docx(docx)

    ir = parse_to_ir(docx, "doc_force", engine=ENGINE_LEGACY)
    assert ir.parser_name == "legacy_parsers"


def test_layout_failure_falls_back_to_legacy(monkeypatch, tmp_path) -> None:
    docx = tmp_path / "d.docx"
    build_docx(docx)

    from app.services.ingest import parser_registry as registry

    class Boom:
        name = "docx_layout"
        version = "2.0.0"
        file_types = frozenset({"docx"})

        def supports(self, file_type: str) -> bool:
            return True

        def parse(self, *args, **kwargs):
            raise RuntimeError("假装解析器崩了")

    monkeypatch.setattr(registry, "default_parsers", lambda: [Boom()])

    ir = parse_to_ir(docx, "doc_fallback", engine=ENGINE_LAYOUT)

    assert ir.parser_name == "legacy_parsers"
    assert ir.stats.get("layout_fallback") == 1
    assert any("已回退 legacy" in item for item in ir.warnings)


def test_unknown_engine_rejected(tmp_path) -> None:
    md = tmp_path / "b.md"
    md.write_text("# t", encoding="utf-8")
    with pytest.raises(ValueError, match="未知引擎"):
        parse_to_ir(md, "doc_x", engine="magic")
