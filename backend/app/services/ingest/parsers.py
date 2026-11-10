"""多格式文档解析：PDF / PPTX / DOCX / MD / TXT / 图片。

所有解析器统一输出 ParseResult，下游分块与向量化不感知原始格式。
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from app.schemas.document import ParsedBlock, ParseResult

SUPPORTED_SUFFIXES = {".pdf", ".pptx", ".docx", ".md", ".txt", ".png", ".jpg", ".jpeg"}

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg"}

_CJK = r"\u4e00-\u9fff"

# 内嵌图片抽取上限与最小尺寸：过滤图标级碎片，避免无谓的视觉模型调用
MIN_IMAGE_BYTES = 1024
MAX_EMBEDDED_IMAGES = 40


class UnsupportedFormatError(ValueError):
    """不支持的文档格式。"""


def _image_count(result: ParseResult) -> int:
    return sum(1 for block in result.blocks if block.block_type == "image")


def _append_image_block(
    result: ParseResult, page_no: int, data: bytes, suffix: str, label: str
) -> None:
    """按尺寸过滤后追加一个图片块；超过上限则停止并置告警。"""
    if _image_count(result) >= MAX_EMBEDDED_IMAGES:
        result.warnings.append(f"图片数量超过 {MAX_EMBEDDED_IMAGES} 张，其余未抽取")
        return
    if not data or len(data) < MIN_IMAGE_BYTES:
        result.warnings.append(f"{label}的图片过小或为空，已跳过")
        return
    result.blocks.append(
        ParsedBlock(
            text="",
            page_no=page_no,
            block_type="image",
            image_bytes=data,
            image_suffix=(suffix or "png").lstrip("."),
        )
    )


def _append_pdf_images(result: ParseResult, doc, images, page_no: int) -> None:  # noqa: ANN001
    for item in images:
        if _image_count(result) >= MAX_EMBEDDED_IMAGES:
            result.warnings.append(f"图片数量超过 {MAX_EMBEDDED_IMAGES} 张，其余未抽取")
            return
        try:
            info = doc.extract_image(item[0])
        except Exception:  # noqa: BLE001
            result.warnings.append(f"第 {page_no} 页的图片无法抽取，已跳过")
            continue
        _append_image_block(
            result, page_no, info.get("image") or b"", info.get("ext", "png"), f"第 {page_no} 页"
        )


def _append_pptx_picture(result: ParseResult, shape, page_no: int) -> None:  # noqa: ANN001
    try:
        image = shape.image
        data, suffix = image.blob, image.ext
    except Exception:  # noqa: BLE001
        result.warnings.append(f"第 {page_no} 页的图片无法抽取，已跳过")
        return
    _append_image_block(result, page_no, data, suffix, f"第 {page_no} 页")


def detect_doc_type(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise UnsupportedFormatError(f"不支持的格式：{suffix}")
    if suffix in IMAGE_SUFFIXES:
        return "image"
    return suffix.lstrip(".")


def _normalize(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    return text.strip()


def _parse_pdf(path: Path) -> ParseResult:
    import fitz

    result = ParseResult()
    with fitz.open(path) as doc:
        result.page_count = doc.page_count
        for index, page in enumerate(doc, start=1):
            text = _normalize(page.get_text("text"))
            if text:
                result.blocks.append(ParsedBlock(text=text, page_no=index))
            images = page.get_images(full=True)
            if images:
                _append_pdf_images(result, doc, images, index)
    return result


def _parse_pptx(path: Path) -> ParseResult:
    from pptx import Presentation

    result = ParseResult()
    presentation = Presentation(str(path))
    result.page_count = len(presentation.slides)
    for index, slide in enumerate(presentation.slides, start=1):
        parts: list[str] = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                text = _normalize(shape.text_frame.text)
                if text:
                    parts.append(text)
            if getattr(shape, "has_table", False):
                parts.append(_table_to_markdown(shape.table))
            if shape.shape_type == 13:  # PICTURE
                _append_pptx_picture(result, shape, index)
        if parts:
            result.blocks.append(ParsedBlock(text="\n".join(parts), page_no=index))
    return result


def _table_to_markdown(table) -> str:  # noqa: ANN001
    rows: list[list[str]] = []
    for row in table.rows:
        rows.append([_normalize(cell.text) for cell in row.cells])
    if not rows:
        return ""
    width = max(len(row) for row in rows)
    lines = []
    for position, row in enumerate(rows):
        padded = row + [""] * (width - len(row))
        lines.append("| " + " | ".join(padded) + " |")
        if position == 0:
            lines.append("| " + " | ".join(["---"] * width) + " |")
    return "\n".join(lines)


def _parse_docx(path: Path) -> ParseResult:
    from docx import Document

    document = Document(str(path))
    result = ParseResult(page_count=1)
    buffer: list[str] = []

    for paragraph in document.paragraphs:
        text = _normalize(paragraph.text)
        if not text:
            continue
        style = (paragraph.style.name or "").lower()
        if style.startswith("heading") and buffer:
            result.blocks.append(ParsedBlock(text="\n".join(buffer)))
            buffer = []
        buffer.append(text)

    for table in document.tables:
        buffer.append(_table_to_markdown(table))

    if buffer:
        result.blocks.append(ParsedBlock(text="\n".join(buffer)))

    # 抽取内嵌图片（位置信息在 DOCX 里不可靠，统一记为第 1 页）
    for rel in document.part.rels.values():
        if "image" not in rel.reltype or _image_count(result) >= MAX_EMBEDDED_IMAGES:
            continue
        try:
            part = rel.target_part
            data = part.blob
            suffix = part.partname.ext.lstrip(".")
        except Exception:  # noqa: BLE001
            continue
        _append_image_block(result, 1, data, suffix, "DOCX 内")
    return result


def _parse_markdown(path: Path) -> ParseResult:
    raw = _normalize(path.read_text(encoding="utf-8"))
    result = ParseResult(page_count=1)
    if not raw:
        return result

    sections: list[tuple[int, str]] = []
    current_level = 0
    current_lines: list[str] = []

    for line in raw.split("\n"):
        match = re.match(r"^(#{1,6})\s+(.*)$", line)
        if match:
            if current_lines:
                sections.append((current_level, "\n".join(current_lines).strip()))
            current_level = len(match.group(1))
            current_lines = [match.group(2).strip()]
        else:
            current_lines.append(line)

    if current_lines:
        sections.append((current_level, "\n".join(current_lines).strip()))

    page = 1
    for level, text in sections:
        if not text:
            continue
        result.blocks.append(
            ParsedBlock(text=text, page_no=page, block_type="title", level=level or None)
        )
        page += 1
    result.page_count = max(page - 1, 1)
    return result


def _parse_txt(path: Path) -> ParseResult:
    raw = _normalize(path.read_text(encoding="utf-8", errors="replace"))
    result = ParseResult(page_count=1)
    if raw:
        result.blocks.append(ParsedBlock(text=raw))
    return result


def _parse_image(path: Path) -> ParseResult:
    """独立图片：只登记图片块，多模态描述由 ingest 层的 enrich_images 统一补齐。

    解析器保持纯函数（不发起网络请求），避免测试依赖外部视觉模型。
    """
    result = ParseResult(page_count=1)
    result.blocks.append(ParsedBlock(text="", page_no=1, block_type="image", image_path=str(path)))
    return result


_PARSERS = {
    "pdf": _parse_pdf,
    "pptx": _parse_pptx,
    "docx": _parse_docx,
    "md": _parse_markdown,
    "txt": _parse_txt,
    "image": _parse_image,
}


def parse_document(path: str | Path) -> ParseResult:
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"文件不存在：{file_path}")
    doc_type = detect_doc_type(file_path)
    return _PARSERS[doc_type](file_path)


def file_sha256(path: str | Path, chunk_size: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(chunk_size), b""):
            digest.update(block)
    return digest.hexdigest()


__all__ = [
    "SUPPORTED_SUFFIXES",
    "UnsupportedFormatError",
    "detect_doc_type",
    "file_sha256",
    "parse_document",
]
