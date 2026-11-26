"""表格抽取测试：DOCX 合并单元格、PDF 线框表格、检索文本序列化。"""

from __future__ import annotations

import pymupdf
from app.services.ingest.ir import TableBlock, TableCell, validate
from app.services.ingest.pdf_layout import parse_pdf_layout
from app.services.ingest.tables import (
    extract_docx_tables,
    extract_pdf_tables,
    table_to_retrieval_text,
)

PAGE_W, PAGE_H = 595.0, 842.0


# ---------- 序列化 ----------


def test_retrieval_text_contains_topic_section_header_and_rows() -> None:
    table = TableBlock(
        table_id="t1",
        page_no=1,
        caption="员工差旅住宿标准",
        headers=[["职级", "住宿标准", "审批要求"]],
        rows=[["普通员工", "300元", "部门审批"], ["部门经理", "500元", "分管领导审批"]],
        cells=[
            TableCell(0, 0, "普通员工"),
            TableCell(0, 1, "300元"),
            TableCell(0, 2, "部门审批"),
        ],
    )
    text = table_to_retrieval_text(table, section_path=["差旅管理制度"])

    assert "表格主题：员工差旅住宿标准" in text
    assert "所属章节：差旅管理制度" in text
    assert "职级 | 住宿标准 | 审批要求" in text
    assert "普通员工，住宿标准300元，审批要求部门审批" in text


def test_retrieval_text_empty_table_returns_blank() -> None:
    assert table_to_retrieval_text(TableBlock(table_id="t0")) == ""


# ---------- DOCX ----------


def build_docx(path) -> None:
    from docx import Document

    doc = Document()
    doc.add_heading("差旅管理制度", level=1)
    table = doc.add_table(rows=3, cols=3)
    data = [
        ["职级", "住宿标准", "审批要求"],
        ["普通员工", "300元", "部门审批"],
        ["部门经理", "500元", "分管领导审批"],
    ]
    for row_index, row in enumerate(data):
        for col_index, value in enumerate(row):
            table.cell(row_index, col_index).text = value
    doc.save(str(path))


def test_extract_docx_plain_table(tmp_path) -> None:
    docx = tmp_path / "plain.docx"
    build_docx(docx)

    tables = extract_docx_tables(docx, document_id="docx1")

    assert len(tables) == 1
    table = tables[0]
    assert table.headers == [["职级", "住宿标准", "审批要求"]]
    assert table.rows == [["普通员工", "300元", "部门审批"], ["部门经理", "500元", "分管领导审批"]]
    assert len(table.cells) == 9
    assert table.table_id.startswith("docx1:tbl1:")
    assert table.structure_confidence == 0.9


def test_extract_docx_merged_cells(tmp_path) -> None:
    from docx import Document

    path = tmp_path / "merged.docx"
    doc = Document()
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "合并表头"
    table.cell(1, 0).text = "A"
    table.cell(1, 1).text = "B"
    table.cell(0, 0).merge(table.cell(0, 1))
    doc.save(str(path))

    tables = extract_docx_tables(path, document_id="docx2")
    assert tables
    table = tables[0]

    merged = [cell for cell in table.cells if cell.col_span > 1]
    assert merged, "横向合并未被识别为 col_span"
    assert any(item["col_span"] > 1 for item in table.merged_cells)


# ---------- PDF ----------


def build_table_pdf(path) -> None:
    doc = pymupdf.open()
    page = doc.new_page(width=PAGE_W, height=PAGE_H)
    left, top, right, bottom = 72.0, 150.0, 500.0, 300.0
    col_edges = [left, 210.0, 340.0, right]
    row_edges = [top, 200.0, 250.0, bottom]

    for x in col_edges:
        page.draw_line(pymupdf.Point(x, top), pymupdf.Point(x, bottom))
    for y in row_edges:
        page.draw_line(pymupdf.Point(left, y), pymupdf.Point(right, y))

    # 用 ASCII：PDF 内置字体不含中文字形，插入中文会被替换成占位符，测不出真实抽取
    data = [
        ["Level", "Limit", "Approval"],
        ["Staff", "300 CNY", "Dept"],
        ["Manager", "500 CNY", "Director"],
    ]
    for row_index, row in enumerate(data):
        for col_index, value in enumerate(row):
            page.insert_text(
                (col_edges[col_index] + 4, row_edges[row_index] + 30),
                value,
                fontsize=10,
            )
    doc.save(str(path))
    doc.close()


def test_extract_pdf_table_structure(tmp_path) -> None:
    pdf = tmp_path / "table.pdf"
    build_table_pdf(pdf)

    doc = pymupdf.open(str(pdf))
    tables = extract_pdf_tables(doc[0], 1, document_id="pdf1", page_width=PAGE_W, page_height=PAGE_H)
    doc.close()

    assert tables, "未检测到表格"
    table = tables[0]
    assert "Level" in table.headers[0]
    assert len(table.rows) >= 2
    assert table.bbox is not None
    assert table.structure_confidence == 0.7


def test_parser_emits_table_block_and_drops_duplicated_text(tmp_path) -> None:
    pdf = tmp_path / "table2.pdf"
    build_table_pdf(pdf)

    ir = parse_pdf_layout(pdf, "doc_tbl")

    tables = [block for block in ir.blocks if block.block_type == "table"]
    assert tables, "解析结果没有 table 块"
    assert ir.stats["tables"] == 1

    table_block = tables[0]
    assert table_block.table is not None
    assert "Level" in table_block.text
    assert validate(ir).ok

    # 表格区域内的文本不应再以段落形式重复出现
    paragraphs = [b for b in ir.blocks if b.block_type == "paragraph"]
    assert all("300 CNY" not in b.text for b in paragraphs)


def test_extract_tables_can_be_disabled(tmp_path) -> None:
    from app.services.ingest.pdf_layout.lines import LayoutOptions

    pdf = tmp_path / "table3.pdf"
    build_table_pdf(pdf)

    ir = parse_pdf_layout(pdf, "doc_tbl_off", options=LayoutOptions(extract_tables=False))

    assert ir.stats["tables"] == 0
    assert not [b for b in ir.blocks if b.block_type == "table"]
