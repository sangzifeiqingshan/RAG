"""兼容层：现有 ParseResult -> Document IR。

存在的意义：v2 期间两套结构并存，老解析器（`parsers.py`）必须能继续跑通，
同时把能确定的元信息（页码、章节）带进 IR，不能确定的显式标原因。
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path

from app.schemas.document import ParsedBlock, ParseResult
from app.services.ingest.ir.schema import (
    DocumentBlock,
    DocumentIR,
    ImageBlock,
    TableBlock,
    TableCell,
    make_block_id,
)

ImageSink = Callable[[bytes, str], str]

# 这些格式在当前实现里没有真实分页信息，IR 里必须置 None 并说明原因
NO_PAGINATION_TYPES = {"docx", "md", "txt"}
LEGACY_BLOCK_TYPE = {
    "text": "paragraph",
    "title": "title",
    "table": "table",
    "image": "image",
}


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _table_from_markdown(text: str, table_id: str, page_no: int | None) -> TableBlock | None:
    """把 Markdown 表格还原成 cells；解析不出结构时返回 None（不造假结构）。"""
    lines = [line.strip() for line in text.strip().splitlines() if line.strip().startswith("|")]
    rows: list[list[str]] = []
    for line in lines:
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if cells and all(set(cell) <= {"-", ":"} and cell for cell in cells):
            continue  # 分隔行
        rows.append(cells)
    if len(rows) < 2:
        return None
    width = max(len(row) for row in rows)
    normalized = [row + [""] * (width - len(row)) for row in rows]
    cells = [
        TableCell(row=row_index, col=col_index, text=value, is_header=row_index == 0)
        for row_index, row in enumerate(normalized)
        for col_index, value in enumerate(row)
    ]
    return TableBlock(
        table_id=table_id,
        page_no=page_no,
        headers=[normalized[0]],
        rows=normalized[1:],
        cells=cells,
        structure_confidence=0.5,  # 从文本反推的结构，置信度低
    )


def _image_block(
    block: ParsedBlock,
    image_id: str,
    page_no: int | None,
    image_sink: ImageSink | None,
    warnings: list[str],
) -> ImageBlock:
    data = block.image_bytes
    suffix = (block.image_suffix or "png").lstrip(".")
    if not data and block.image_path:
        path = Path(block.image_path)
        if path.is_file():
            data = path.read_bytes()
            suffix = path.suffix.lstrip(".") or suffix

    if not data:
        warnings.append(f"{image_id} 图片内容为空")
        return ImageBlock(
            image_id=image_id,
            image_path=block.image_path or "",
            page_no=page_no,
            extraction_status="failed",
        )

    digest = _sha256(data)
    if image_sink is not None:
        try:
            stored_path = image_sink(data, suffix)
        except Exception as exc:  # noqa: BLE001 - 落盘失败降级，不阻断
            warnings.append(f"{image_id} 图片落盘失败：{type(exc).__name__}")
            stored_path = ""
    else:
        stored_path = block.image_path or ""
        if not stored_path:
            warnings.append(f"{image_id} 图片未落盘（未提供 image_sink）")

    status = "ok" if stored_path else "partial"
    return ImageBlock(
        image_id=image_id,
        image_path=stored_path,
        image_hash=digest,
        page_no=page_no,
        extraction_status=status,
    )


def from_parse_result(
    result: ParseResult,
    *,
    document_id: str,
    filename: str = "",
    file_type: str = "",
    parser_name: str = "legacy_parsers",
    parser_version: str = "1.0.0",
    content_hash: str = "",
    image_sink: ImageSink | None = None,
) -> DocumentIR:
    """把老解析结果映射成 IR。

    - 页码：pdf/pptx 保留真实页码；docx/md/txt 置 None 并写 `page_reason`。
    - 章节：Markdown 的 heading 层级还原成 `section_path` 栈。
    - 图片：优先用内存字节；给了 `image_sink` 就落盘，否则如实标 `partial`。
    - 派生内容：不在这里生成（OCR / 视觉描述由后续阶段写入）。
    """
    warnings: list[str] = list(result.warnings)
    blocks: list[DocumentBlock] = []
    counters: dict[tuple[str, str], int] = {}
    order_counters: dict[str, int] = {}
    section_stack: list[str] = []

    for index, parsed in enumerate(result.blocks):
        block_type = LEGACY_BLOCK_TYPE.get(parsed.block_type, "paragraph")

        if file_type in NO_PAGINATION_TYPES or file_type == "image":
            page_no: int | None = None
            page_reason = "single_image" if file_type == "image" else "no_real_pagination"
        else:
            page_no = parsed.page_no
            page_reason = ""

        token = "px" if page_no is None else f"p{page_no}"
        key = (token, block_type)
        counters[key] = counters.get(key, 0) + 1
        seq = counters[key]
        # reading_order 按"页内整体顺序"计数，而不是按类型计数，否则同页多类型会撞号
        order_counters[token] = order_counters.get(token, 0) + 1
        reading_order = order_counters[token]
        block_id = make_block_id(document_id, page_no, block_type, seq)

        source_location: dict = {"legacy_index": index}
        if page_reason:
            source_location["page_reason"] = page_reason
        if parsed.level:
            source_location["level"] = parsed.level

        metadata: dict = {}
        text = parsed.text

        if block_type == "title" and parsed.level:
            # Markdown 层级还原：level 1 清空栈，level n 截断到 n-1 再压入
            level = max(int(parsed.level), 1)
            section_stack = section_stack[: level - 1]
            if text.strip():
                section_stack.append(text.strip())
        elif block_type == "title" and text.strip():
            section_stack = [text.strip()]

        if block_type == "table":
            table = _table_from_markdown(text, block_id, page_no)
            if table is not None:
                metadata["table"] = table
            else:
                block_type = "paragraph"
                warnings.append(f"{block_id} 表格文本无法还原结构，已按段落处理")

        if block_type == "image":
            image_id = block_id.replace(":i", ":img").replace(":fg", ":fig")
            metadata["image"] = _image_block(parsed, image_id, page_no, image_sink, warnings)

        blocks.append(
            DocumentBlock(
                block_id=block_id,
                document_id=document_id,
                page_no=page_no,
                block_type=block_type,
                text=text,
                section_path=list(section_stack) if block_type != "title" else list(section_stack[:-1]),
                reading_order=reading_order,
                source_location=source_location,
                metadata=metadata,
            )
        )

    return DocumentIR(
        document_id=document_id,
        filename=filename,
        file_type=file_type,
        page_count=max(int(result.page_count), 1),
        parser_name=parser_name,
        parser_version=parser_version,
        content_hash=content_hash,
        blocks=blocks,
        warnings=warnings,
    )
