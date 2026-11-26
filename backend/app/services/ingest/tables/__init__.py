"""表格结构化：抽取（DOCX / PDF）+ 序列化（结构化 JSON / 检索文本）。

原则：结构化结果与检索文本分开产出——`text` 永远是原文渲染，检索文本是派生。
"""

from app.services.ingest.tables.docx_tables import extract_docx_tables
from app.services.ingest.tables.pdf_tables import extract_pdf_tables
from app.services.ingest.tables.serializer import table_to_retrieval_text

__all__ = ["extract_docx_tables", "extract_pdf_tables", "table_to_retrieval_text"]
