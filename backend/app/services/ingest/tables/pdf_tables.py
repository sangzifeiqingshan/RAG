"""PDF 表格抽取：基于 PyMuPDF `find_tables()` 的线框/文本对齐检测。

限制（如实记录）：
- 只处理"有可见线框或对齐良好"的表格；扫描件需要先 OCR（B4）后再做表格识别；
- 合并单元格无法从 PDF 精确还原，`structure_confidence` 相应下调；
- 跨页续表在 B5 只做"标记"，合并策略在后续批次接入。
"""

from __future__ import annotations

import hashlib

from app.services.ingest.ir.schema import BBox, TableBlock, TableCell


def _clean(value) -> str:  # noqa: ANN001
    if value is None:
        return ""
    return str(value).replace("\n", " ").strip()


def extract_pdf_tables(
    page,  # noqa: ANN001 - pymupdf.Page
    page_no: int,
    *,
    document_id: str = "",
    page_width: float | None = None,
    page_height: float | None = None,
) -> list[TableBlock]:
    """抽取单页表格；任何异常都返回空列表（不能因为表格失败拖垮整页）。"""
    try:
        finder = page.find_tables()
        found = list(getattr(finder, "tables", []) or [])
    except Exception:  # noqa: BLE001
        return []

    tables: list[TableBlock] = []
    for index, table in enumerate(found, start=1):
        try:
            raw_rows = table.extract()
        except Exception:  # noqa: BLE001
            continue
        rows = [[_clean(cell) for cell in row] for row in (raw_rows or [])]
        rows = [row for row in rows if any(cell for cell in row)]
        if len(rows) < 2:  # 至少表头 + 一行数据，否则当成段落
            continue

        width = max(len(row) for row in rows)
        rows = [row + [""] * (width - len(row)) for row in rows]

        cells = [
            TableCell(row=row_index, col=col_index, text=value, is_header=row_index == 0)
            for row_index, row in enumerate(rows)
            for col_index, value in enumerate(row)
        ]

        bbox = None
        raw_bbox = getattr(table, "bbox", None)
        if raw_bbox and len(raw_bbox) == 4:
            bbox = BBox(
                x0=float(raw_bbox[0]),
                y0=float(raw_bbox[1]),
                x1=float(raw_bbox[2]),
                y1=float(raw_bbox[3]),
                page_width=page_width,
                page_height=page_height,
            )

        payload = hashlib.sha256("|".join(",".join(row) for row in rows).encode()).hexdigest()[:8]
        prefix = f"{document_id}:p{page_no}" if document_id else f"p{page_no}"
        tables.append(
            TableBlock(
                table_id=f"{prefix}:tbl{index}:{payload}",
                page_no=page_no,
                headers=[rows[0]],
                rows=rows[1:],
                cells=cells,
                merged_cells=[],  # PDF 无法可靠还原合并单元格
                bbox=bbox,
                structure_confidence=0.7,
            )
        )
    return tables
