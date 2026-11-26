"""PPTX 结构化解析（B6）。"""

from app.services.ingest.pptx_layout.parser import (
    PARSER_NAME,
    PARSER_VERSION,
    PptxLayoutParser,
    parse_pptx_layout,
)

__all__ = ["PARSER_NAME", "PARSER_VERSION", "PptxLayoutParser", "parse_pptx_layout"]
