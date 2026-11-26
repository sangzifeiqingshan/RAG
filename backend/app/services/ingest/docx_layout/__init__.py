"""DOCX 结构化解析（B6）。"""

from app.services.ingest.docx_layout.parser import (
    PARSER_NAME,
    PARSER_VERSION,
    DocxLayoutParser,
    parse_docx_layout,
)

__all__ = ["PARSER_NAME", "PARSER_VERSION", "DocxLayoutParser", "parse_docx_layout"]
