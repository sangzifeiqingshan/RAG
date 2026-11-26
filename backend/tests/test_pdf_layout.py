"""PDF 布局解析测试：行分类、分栏、阅读顺序、字段填充。"""

from __future__ import annotations

import pymupdf
import pytest
from app.services.ingest.ir import validate
from app.services.ingest.pdf_layout import (
    LayoutLine,
    LayoutOptions,
    classify_line,
    detect_column_split,
    order_lines,
    parse_pdf_layout,
)
from app.services.ingest.pdf_layout.lines import count_repeated

PAGE_W, PAGE_H = 595.0, 842.0


def make_line(text: str, bbox: tuple[float, float, float, float], size: float = 10.0,
              bold: bool = False, page: int = 1) -> LayoutLine:
    return LayoutLine(text=text, bbox=bbox, size=size, bold=bold, page_no=page)


# ---------- 纯函数 ----------


def test_classify_header_and_footer_by_position() -> None:
    options = LayoutOptions()
    header = make_line("公司机密", (72, 20, 200, 34))
    footer = make_line("第 1 页", (72, 800, 120, 814))
    body = make_line("正文内容", (72, 400, 300, 414))

    assert classify_line(header, page_height=PAGE_H, body_size=10, options=options) == "header"
    assert classify_line(footer, page_height=PAGE_H, body_size=10, options=options) == "footer"
    assert classify_line(body, page_height=PAGE_H, body_size=10, options=options) == "paragraph"


def test_classify_title_needs_size_and_no_sentence_end() -> None:
    options = LayoutOptions()
    big = make_line("第一章 总则", (72, 120, 260, 145), size=16)
    big_sentence = make_line("这是一句很长的话，结尾有标点。", (72, 160, 400, 180), size=16)
    small = make_line("普通正文", (72, 200, 200, 214), size=10)

    assert classify_line(big, page_height=PAGE_H, body_size=10, options=options) == "title"
    assert classify_line(big_sentence, page_height=PAGE_H, body_size=10, options=options) == "paragraph"
    assert classify_line(small, page_height=PAGE_H, body_size=10, options=options) == "paragraph"


def test_classify_list_by_prefix() -> None:
    options = LayoutOptions()
    for prefix in ("• 项目一", "- 项目二", "1. 项目三", "1、项目四", "① 项目五"):
        line = make_line(prefix, (72, 300, 300, 314))
        assert classify_line(line, page_height=PAGE_H, body_size=10, options=options) == "list"


def test_detect_column_split_returns_middle_for_two_columns() -> None:
    options = LayoutOptions()
    lines = [make_line(f"左{i}", (72, 100 + i * 20, 260, 114 + i * 20)) for i in range(3)]
    lines += [make_line(f"右{i}", (330, 100 + i * 20, 520, 114 + i * 20)) for i in range(3)]

    assert detect_column_split(lines, PAGE_W, options) == PAGE_W / 2


def test_detect_column_split_rejects_crossing_line() -> None:
    options = LayoutOptions()
    lines = [make_line(f"左{i}", (72, 100 + i * 20, 260, 114 + i * 20)) for i in range(3)]
    lines += [make_line(f"右{i}", (330, 100 + i * 20, 520, 114 + i * 20)) for i in range(3)]
    lines.append(make_line("标题横跨两栏", (72, 60, 520, 80)))

    assert detect_column_split(lines, PAGE_W, options) is None


def test_order_lines_puts_left_column_first() -> None:
    options = LayoutOptions()
    lines = [make_line(f"右{i}", (330, 100 + i * 20, 520, 114 + i * 20)) for i in range(3)]
    lines += [make_line(f"左{i}", (72, 100 + i * 20, 260, 114 + i * 20)) for i in range(3)]

    ordered = order_lines(lines, PAGE_W, options)
    assert [line.text for line in ordered][:3] == ["左0", "左1", "左2"]
    assert [line.order for line in ordered] == list(range(1, 7))


def test_count_repeated_normalizes_page_numbers() -> None:
    pages = {
        1: [make_line("XX 公司制度", (72, 20, 200, 34)), make_line("第 1 页", (72, 800, 120, 814))],
        2: [make_line("XX 公司制度", (72, 20, 200, 34)), make_line("第 2 页", (72, 800, 120, 814))],
    }
    repeated = count_repeated(pages)
    assert "XX公司制度" in repeated
    assert "第#页" in repeated


# ---------- 集成：真实 PDF ----------


def build_pdf(path, *, columns: bool = False, pages: int = 2) -> None:
    doc = pymupdf.open()
    for page_index in range(1, pages + 1):
        page = doc.new_page(width=PAGE_W, height=PAGE_H)
        page.insert_text((72, 30), "ACME CONFIDENTIAL", fontsize=8)          # 页眉（跨页重复）
        page.insert_text((72, 120), "Chapter One", fontsize=18)              # 标题
        if columns:
            for i in range(4):
                page.insert_text((72, 180 + i * 18), f"Left column line {i}", fontsize=10)
                page.insert_text((330, 180 + i * 18), f"Right column line {i}", fontsize=10)
        else:
            for i in range(3):
                page.insert_text((72, 180 + i * 18), f"Body line {i}", fontsize=10)
        page.insert_text((72, 810), f"Page {page_index}", fontsize=8)        # 页脚（纯页码）
    doc.save(str(path))
    doc.close()


def test_parse_single_column_page(tmp_path) -> None:
    pdf = tmp_path / "single.pdf"
    build_pdf(pdf, pages=2)

    ir = parse_pdf_layout(pdf, "doc_single")

    assert ir.page_count == 2
    assert ir.parser_name == "pdf_layout"
    assert ir.parser_version == "2.0.0"
    result = validate(ir)

    assert result.ok, result.errors
    titles = [b for b in ir.blocks if b.block_type == "title"]
    assert titles and titles[0].text == "Chapter One"
    assert titles[0].bbox is not None
    assert titles[0].source_location["level"] == 1

    body = [b for b in ir.blocks if b.block_type == "paragraph" and "Body line" in b.text]
    assert body, "正文段落没有产出"
    # 连续正文行应合并成一个块
    assert "Body line 0\nBody line 1\nBody line 2" in body[0].text
    # 标题之后的正文应带上章节路径
    assert body[0].section_path == ["Chapter One"]

    # 页眉（跨页重复）与纯页码都被丢弃
    assert ir.stats["dropped_template_lines"] >= 2
    assert all("ACME" not in b.text for b in ir.blocks)
    assert all("Page " not in b.text for b in ir.blocks)


def test_parse_two_column_reading_order(tmp_path) -> None:
    pdf = tmp_path / "two_col.pdf"
    build_pdf(pdf, columns=True, pages=1)

    ir = parse_pdf_layout(pdf, "doc_two")
    body = [b for b in ir.blocks if "column line" in b.text]

    assert body, "双栏正文没有产出"
    joined = "\n".join(b.text for b in body)
    left_pos = joined.find("Left column line 0")
    right_pos = joined.find("Right column line 0")
    assert -1 < left_pos < right_pos, "双栏阅读顺序应为先左后右"
    assert validate(ir).ok


def test_parse_image_block_with_sink(tmp_path) -> None:
    from PIL import Image

    png = tmp_path / "tiny.png"
    Image.new("RGB", (60, 40), (200, 30, 30)).save(png)

    pdf = tmp_path / "with_image.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=PAGE_W, height=PAGE_H)
    page.insert_text((72, 120), "Chapter", fontsize=18)
    page.insert_image(pymupdf.Rect(100, 200, 260, 320), filename=str(png))
    doc.save(str(pdf))
    doc.close()

    stored: list[bytes] = []

    def sink(data: bytes, suffix: str) -> str:
        stored.append(data)
        target = tmp_path / f"img.{suffix}"
        target.write_bytes(data)
        return str(target)

    ir = parse_pdf_layout(pdf, "doc_img", image_sink=sink)
    images = [b for b in ir.blocks if b.block_type == "image"]

    assert images, "图片块没有产出"
    image = images[0].image
    assert image is not None
    assert image.image_hash and image.image_path.endswith("img.png")
    assert image.bbox is not None
    assert stored
    assert validate(ir, verify_image_files=True).ok


def test_parse_without_sink_marks_image_partial(tmp_path) -> None:
    from PIL import Image

    png = tmp_path / "tiny.png"
    Image.new("RGB", (40, 30), (10, 100, 200)).save(png)
    pdf = tmp_path / "no_sink.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=PAGE_W, height=PAGE_H)
    page.insert_image(pymupdf.Rect(100, 200, 240, 300), filename=str(png))
    doc.save(str(pdf))
    doc.close()

    ir = parse_pdf_layout(pdf, "doc_nosink")
    images = [b for b in ir.blocks if b.block_type == "image"]

    assert images
    assert images[0].image is not None
    assert images[0].image.extraction_status == "partial"
    assert validate(ir).ok


def test_non_pdf_content_is_rejected(tmp_path) -> None:
    """后缀伪装成 pdf 也要拒（只校验后缀等于静默成功）。"""
    bad = tmp_path / "x.txt"
    bad.write_text("not a pdf", encoding="utf-8")
    with pytest.raises(ValueError, match="不是有效的 PDF"):
        parse_pdf_layout(bad, "doc_bad")
