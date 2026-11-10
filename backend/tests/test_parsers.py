"""多格式解析器单元测试。"""

from __future__ import annotations

from pathlib import Path

import pytest
from app.services.ingest.parsers import (
    UnsupportedFormatError,
    detect_doc_type,
    file_sha256,
    parse_document,
)


def make_pdf(path: Path) -> Path:
    import fitz

    document = fitz.open()
    first = document.new_page()
    first.insert_text((72, 72), "Page one discusses hybrid retrieval and RRF fusion.")
    second = document.new_page()
    second.insert_text((72, 72), "Page two covers cross encoder reranking.")
    document.save(str(path))
    document.close()
    return path


def make_pptx(path: Path) -> Path:
    from pptx import Presentation
    from pptx.util import Inches

    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[5])
    slide.shapes.title.text = "向量检索概览"
    box = slide.shapes.add_textbox(Inches(1), Inches(2), Inches(6), Inches(1))
    box.text_frame.text = "bge-m3 同时输出稠密与稀疏向量"
    table = slide.shapes.add_table(2, 2, Inches(1), Inches(3), Inches(5), Inches(1)).table
    table.cell(0, 0).text = "方法"
    table.cell(0, 1).text = "召回率"
    table.cell(1, 0).text = "RRF"
    table.cell(1, 1).text = "0.87"
    presentation.save(str(path))
    return path


def make_docx(path: Path) -> Path:
    from docx import Document

    document = Document()
    document.add_heading("第一章 检索架构", level=1)
    document.add_paragraph("混合检索由稠密、稀疏与 BM25 三路组成。")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "组件"
    table.cell(0, 1).text = "作用"
    table.cell(1, 0).text = "Reranker"
    table.cell(1, 1).text = "精排"
    document.save(str(path))
    return path


def make_image(path: Path) -> Path:
    from PIL import Image

    Image.new("RGB", (64, 32), (200, 210, 220)).save(path)
    return path


def make_noise_png(path: Path, size: tuple[int, int] = (96, 96)) -> Path:
    """生成高熵 PNG（体积 > 1KB），用于验证内嵌图片抽取不被尺寸过滤丢弃。"""
    import os

    from PIL import Image

    Image.frombytes("RGB", size, os.urandom(size[0] * size[1] * 3)).save(path)
    return path


def test_detect_doc_type(tmp_path: Path) -> None:
    assert detect_doc_type(tmp_path / "a.pdf") == "pdf"
    assert detect_doc_type(tmp_path / "a.PPTX") == "pptx"
    assert detect_doc_type(tmp_path / "a.jpg") == "image"
    with pytest.raises(UnsupportedFormatError):
        detect_doc_type(tmp_path / "a.xlsx")


def test_parse_txt(tmp_path: Path) -> None:
    path = tmp_path / "note.txt"
    path.write_text("第一行\n第二行\n", encoding="utf-8")
    result = parse_document(path)
    assert len(result.blocks) == 1
    assert "第一行" in result.blocks[0].text
    assert result.page_count == 1


def test_parse_markdown_sections(tmp_path: Path) -> None:
    path = tmp_path / "doc.md"
    path.write_text(
        "# 一级标题\n正文A\n\n## 二级标题\n正文B\n",
        encoding="utf-8",
    )
    result = parse_document(path)
    assert len(result.blocks) == 2
    assert result.blocks[0].block_type == "title"
    assert result.blocks[0].level == 1
    assert result.blocks[1].level == 2
    assert result.blocks[0].page_no == 1
    assert result.blocks[1].page_no == 2


def test_parse_pdf_keeps_page_numbers(tmp_path: Path) -> None:
    path = make_pdf(tmp_path / "sample.pdf")
    result = parse_document(path)
    assert result.page_count == 2
    assert len(result.blocks) == 2
    assert result.blocks[0].page_no == 1
    assert result.blocks[1].page_no == 2
    assert "hybrid retrieval" in result.blocks[0].text


def test_parse_pptx_includes_table(tmp_path: Path) -> None:
    path = make_pptx(tmp_path / "deck.pptx")
    result = parse_document(path)
    assert result.page_count == 1
    text = result.blocks[0].text
    assert "向量检索概览" in text
    assert "| 方法 | 召回率 |" in text
    assert "| RRF | 0.87 |" in text


def test_parse_docx_paragraphs_and_table(tmp_path: Path) -> None:
    path = make_docx(tmp_path / "spec.docx")
    result = parse_document(path)
    joined = "\n".join(block.text for block in result.blocks)
    assert "第一章 检索架构" in joined
    assert "混合检索" in joined
    assert "| Reranker | 精排 |" in joined


def test_parse_image_marks_block(tmp_path: Path) -> None:
    path = make_image(tmp_path / "chart.png")
    result = parse_document(path)
    assert result.blocks[0].block_type == "image"
    assert result.blocks[0].image_path == str(path)
    # 解析器只登记图片块，描述文本由 ingest 层 enrich_images 补齐
    assert result.blocks[0].text == ""


def test_parse_pdf_extracts_embedded_image(tmp_path: Path) -> None:
    import fitz

    png = make_noise_png(tmp_path / "chart.png")
    path = tmp_path / "report.pdf"
    document = fitz.open()
    page = document.new_page()
    page.insert_text((72, 72), "Quarterly revenue chart")
    page.insert_image(fitz.Rect(72, 100, 300, 300), filename=str(png))
    document.save(str(path))
    document.close()

    result = parse_document(path)
    images = [block for block in result.blocks if block.block_type == "image"]
    assert images, "PDF 内嵌图片未被抽取"
    assert images[0].image_bytes
    assert images[0].page_no == 1


def test_parse_pptx_extracts_picture(tmp_path: Path) -> None:
    from pptx import Presentation
    from pptx.util import Inches

    png = make_noise_png(tmp_path / "pic.png")
    path = tmp_path / "deck.pptx"
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[5])
    slide.shapes.title.text = "收入结构"
    slide.shapes.add_picture(str(png), Inches(1), Inches(2), Inches(3), Inches(3))
    presentation.save(str(path))

    result = parse_document(path)
    images = [block for block in result.blocks if block.block_type == "image"]
    assert images, "PPTX 内嵌图片未被抽取"
    assert images[0].image_bytes


def test_parse_docx_extracts_inline_image(tmp_path: Path) -> None:
    from docx import Document
    from docx.shared import Inches

    png = make_noise_png(tmp_path / "pic.png")
    path = tmp_path / "spec.docx"
    document = Document()
    document.add_paragraph("架构图如下")
    document.add_picture(str(png), width=Inches(2))
    document.save(str(path))

    result = parse_document(path)
    images = [block for block in result.blocks if block.block_type == "image"]
    assert images, "DOCX 内嵌图片未被抽取"
    assert images[0].image_bytes


def test_parse_missing_file(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        parse_document(tmp_path / "not_exists.pdf")


def test_file_sha256_is_stable(tmp_path: Path) -> None:
    path = tmp_path / "a.txt"
    path.write_text("same content", encoding="utf-8")
    first = file_sha256(path)
    second = file_sha256(path)
    assert first == second
    assert len(first) == 64
