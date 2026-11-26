"""DOCX 表格抽取：保留行列、合并单元格（gridSpan / vMerge）、多级表头。

python-docx 的 `row.cells` 会把合并区域展开成重复文本，所以这里直接读 OOXML 的
`tr/tc` 网格，按 gridSpan / vMerge 还原结构。
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from app.services.ingest.ir.schema import TableBlock, TableCell


def _cell_text(tc) -> str:  # noqa: ANN001 - docx oxml 元素
    """直接从 OOXML 的 w:t 取文本：CT_Tc 没有 paragraphs 属性。"""
    parts = [
        (node.text or "").strip()
        for node in tc.iter()
        if isinstance(node.tag, str) and node.tag.endswith("}t")
    ]
    return " ".join(part for part in parts if part).strip()


def _grid_span(tc) -> int:  # noqa: ANN001
    tc_pr = tc.tcPr
    if tc_pr is None or tc_pr.gridSpan is None or tc_pr.gridSpan.val is None:
        return 1
    try:
        return max(int(tc_pr.gridSpan.val), 1)
    except (TypeError, ValueError):
        return 1


def _vmerge_state(tc) -> str:  # noqa: ANN001
    """返回 'none' / 'restart' / 'continue'。"""
    tc_pr = tc.tcPr
    if tc_pr is None or tc_pr.vMerge is None:
        return "none"
    value = tc_pr.vMerge.val
    if value is None or str(value).lower() == "continue":
        return "continue"
    return "restart"


def build_table_block(tbl, *, table_id: str, page_no: int | None = None) -> TableBlock | None:  # noqa: ANN001
    """把一个 w:tbl 元素还原成 TableBlock；结构不足（无行）时返回 None。"""
    rows_raw = getattr(tbl, "tr_lst", [])
    if not rows_raw:
        return None

    rows: list[list[str]] = []
    cells: list[TableCell] = []
    merged: list[dict] = []
    # 纵向合并的起始位置：col_index -> (起始行, cells 下标)
    vmerge_origin: dict[int, tuple[int, int]] = {}

    for row_index, tr in enumerate(rows_raw):
        row_values: list[str] = []
        col_index = 0
        for tc in getattr(tr, "tc_lst", []):
            span = _grid_span(tc)
            state = _vmerge_state(tc)
            text = _cell_text(tc)

            if state == "continue" and col_index in vmerge_origin:
                start_row, start_cell = vmerge_origin[col_index]
                cells[start_cell].row_span += 1
                merged.append(
                    {
                        "row": start_row,
                        "col": col_index,
                        "row_span": cells[start_cell].row_span,
                        "col_span": cells[start_cell].col_span,
                    }
                )
            else:
                cells.append(
                    TableCell(
                        row=row_index,
                        col=col_index,
                        text=text,
                        col_span=span,
                        is_header=row_index == 0,
                    )
                )
                if state == "restart":
                    vmerge_origin[col_index] = (row_index, len(cells) - 1)
                if span > 1:
                    merged.append(
                        {"row": row_index, "col": col_index, "row_span": 1, "col_span": span}
                    )

            row_values.append(text)
            row_values.extend([""] * (span - 1))
            col_index += span

        if row_values:
            rows.append(row_values)

    if not rows:
        return None

    return TableBlock(
        table_id=table_id,
        page_no=page_no,
        headers=rows[:1],
        rows=rows[1:],
        cells=cells,
        merged_cells=merged,
        structure_confidence=0.9,
    )


def extract_docx_tables(path: str | Path, *, document_id: str = "") -> list[TableBlock]:
    """抽取 DOCX 中的全部表格（按 document.tables 顺序）；单表失败不影响其他表。"""
    from docx import Document

    document = Document(str(path))
    tables: list[TableBlock] = []

    for index, table in enumerate(document.tables, start=1):
        payload = hashlib.sha256(f"{document_id}:{index}".encode()).hexdigest()[:8]
        table_id = f"{document_id}:tbl{index}:{payload}" if document_id else f"tbl{index}:{payload}"
        block = build_table_block(table._tbl, table_id=table_id, page_no=None)
        if block is not None:
            tables.append(block)

    return tables
