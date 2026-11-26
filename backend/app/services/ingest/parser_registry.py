"""解析器注册表与统一入口（B6）。

两套引擎并存：
- `layout`：pdf_layout / docx_layout / pptx_layout —— 产出带结构的 DocumentIR；
- `legacy`：现有 `parsers.py` + `ir.compat` —— 保证 md/txt/图片与"回退"路径可用。

回退策略：layout 解析抛异常时自动降级到 legacy，并在 IR.warnings 里写明原因，
不让一次解析失败变成整篇入库失败。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from app.services.ingest.docx_layout.parser import DocxLayoutParser
from app.services.ingest.ir.compat import from_parse_result
from app.services.ingest.ir.schema import DocumentIR
from app.services.ingest.parsers import detect_doc_type, parse_document
from app.services.ingest.pdf_layout.parser import PdfLayoutParser
from app.services.ingest.pptx_layout.parser import PptxLayoutParser

log = logging.getLogger(__name__)

ENGINE_LAYOUT = "layout"
ENGINE_LEGACY = "legacy"


@runtime_checkable
class BaseDocumentParser(Protocol):
    """所有结构化解析器的统一接口。"""

    name: str
    version: str
    file_types: frozenset[str]

    def supports(self, file_type: str) -> bool: ...

    def parse(self, path: str | Path, document_id: str, **kwargs: Any) -> DocumentIR: ...


def default_parsers() -> list[BaseDocumentParser]:
    return [PdfLayoutParser(), DocxLayoutParser(), PptxLayoutParser()]


def available_parsers() -> dict[str, dict[str, str]]:
    """返回 {file_type: {"name":..., "version":...}}，供配置/文档/前端展示。"""
    registry: dict[str, dict[str, str]] = {}
    for parser in default_parsers():
        for file_type in parser.file_types:
            registry[file_type] = {"name": parser.name, "version": parser.version}
    return registry


def _resolve_parser(file_type: str) -> BaseDocumentParser | None:
    for parser in default_parsers():
        if parser.supports(file_type):
            return parser
    return None


def _parse_with_legacy(
    path: Path, document_id: str, file_type: str, image_sink
) -> DocumentIR:
    parsed = parse_document(path)
    return from_parse_result(
        parsed,
        document_id=document_id,
        filename=path.name,
        file_type=file_type,
        parser_name="legacy_parsers",
        parser_version="1.0.0",
        image_sink=image_sink,
    )


def parse_to_ir(
    path: str | Path,
    document_id: str,
    *,
    engine: str = ENGINE_LAYOUT,
    image_sink=None,
    ocr_service=None,
    options=None,
) -> DocumentIR:
    """统一入口：按引擎选择解析器；layout 失败自动回退 legacy。"""
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"文件不存在：{file_path}")
    file_type = detect_doc_type(file_path)

    if engine not in {ENGINE_LAYOUT, ENGINE_LEGACY}:
        raise ValueError(f"未知引擎：{engine}")

    if engine == ENGINE_LEGACY:
        return _parse_with_legacy(file_path, document_id, file_type, image_sink)

    parser = _resolve_parser(file_type)
    if parser is None:
        # md / txt / image 没有结构化解析器，直接走 legacy（不是失败）
        return _parse_with_legacy(file_path, document_id, file_type, image_sink)

    try:
        if file_type == "pdf":
            return parser.parse(
                file_path,
                document_id,
                image_sink=image_sink,
                ocr_service=ocr_service,
                options=options,
            )
        return parser.parse(file_path, document_id, image_sink=image_sink)
    except Exception as exc:  # noqa: BLE001 - 解析失败必须降级而不是整篇失败
        log.warning(
            "结构化解析失败，回退 legacy：parser=%s file=%s err=%s: %s",
            parser.name,
            file_path.name,
            type(exc).__name__,
            exc,
        )
        fallback = _parse_with_legacy(file_path, document_id, file_type, image_sink)
        fallback.warnings.append(
            f"结构化解析（{parser.name}）失败，已回退 legacy：{type(exc).__name__}: {exc}"
        )
        fallback.stats["layout_fallback"] = 1
        return fallback


__all__ = [
    "ENGINE_LAYOUT",
    "ENGINE_LEGACY",
    "BaseDocumentParser",
    "available_parsers",
    "default_parsers",
    "parse_to_ir",
]
