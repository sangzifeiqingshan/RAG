"""PDF 布局解析（B3）：span 级坐标 + 块分类 + 阅读顺序 + 页眉页脚去重。

产出 `DocumentIR`，与旧的 `services/ingest/parsers.py` 并存（旧路径不动）。
"""

from app.services.ingest.pdf_layout.lines import (
    LayoutLine,
    LayoutOptions,
    classify_line,
    detect_column_split,
    order_lines,
)
from app.services.ingest.pdf_layout.parser import PdfLayoutParser, parse_pdf_layout

__all__ = [
    "LayoutLine",
    "LayoutOptions",
    "PdfLayoutParser",
    "classify_line",
    "detect_column_split",
    "order_lines",
    "parse_pdf_layout",
]
