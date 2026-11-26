"""IR 序列化：dataclass <-> dict <-> JSON。

约束：
- 只序列化 IR 结构本身，不掺业务字段；
- metadata 里的 TableBlock / ImageBlock 按固定键名还原；
- 未知 metadata 键原样透传（要求 JSON 可序列化，否则降级为 str）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.services.ingest.ir.schema import (
    BBox,
    DocumentBlock,
    DocumentIR,
    ImageBlock,
    TableBlock,
    TableCell,
)

TABLE_KEY = "table"
IMAGE_KEY = "image"


def _bbox_to_dict(box: BBox | None) -> dict[str, Any] | None:
    if box is None:
        return None
    return {
        "x0": box.x0,
        "y0": box.y0,
        "x1": box.x1,
        "y1": box.y1,
        "page_width": box.page_width,
        "page_height": box.page_height,
    }


def _bbox_from_dict(data: dict[str, Any] | None) -> BBox | None:
    if not data:
        return None
    return BBox(
        x0=float(data["x0"]),
        y0=float(data["y0"]),
        x1=float(data["x1"]),
        y1=float(data["y1"]),
        page_width=data.get("page_width"),
        page_height=data.get("page_height"),
    )


def _table_to_dict(table: TableBlock) -> dict[str, Any]:
    return {
        "table_id": table.table_id,
        "page_no": table.page_no,
        "caption": table.caption,
        "headers": table.headers,
        "rows": table.rows,
        "cells": [
            {
                "row": cell.row,
                "col": cell.col,
                "text": cell.text,
                "row_span": cell.row_span,
                "col_span": cell.col_span,
                "is_header": cell.is_header,
            }
            for cell in table.cells
        ],
        "merged_cells": table.merged_cells,
        "continuation_id": table.continuation_id,
        "bbox": _bbox_to_dict(table.bbox),
        "structure_confidence": table.structure_confidence,
    }


def _table_from_dict(data: dict[str, Any]) -> TableBlock:
    return TableBlock(
        table_id=data["table_id"],
        page_no=data.get("page_no"),
        caption=data.get("caption", ""),
        headers=[list(row) for row in data.get("headers", [])],
        rows=[list(row) for row in data.get("rows", [])],
        cells=[
            TableCell(
                row=int(cell["row"]),
                col=int(cell["col"]),
                text=cell.get("text", ""),
                row_span=int(cell.get("row_span", 1)),
                col_span=int(cell.get("col_span", 1)),
                is_header=bool(cell.get("is_header", False)),
            )
            for cell in data.get("cells", [])
        ],
        merged_cells=list(data.get("merged_cells", [])),
        continuation_id=data.get("continuation_id"),
        bbox=_bbox_from_dict(data.get("bbox")),
        structure_confidence=data.get("structure_confidence"),
    )


def _image_to_dict(image: ImageBlock) -> dict[str, Any]:
    return {
        "image_id": image.image_id,
        "image_path": image.image_path,
        "image_hash": image.image_hash,
        "page_no": image.page_no,
        "bbox": _bbox_to_dict(image.bbox),
        "caption": image.caption,
        "ocr_text": image.ocr_text,
        "ocr_confidence": image.ocr_confidence,
        "vision_description": image.vision_description,
        "vision_model": image.vision_model,
        "related_section": image.related_section,
        "is_decorative": image.is_decorative,
        "extraction_status": image.extraction_status,
    }


def _image_from_dict(data: dict[str, Any]) -> ImageBlock:
    return ImageBlock(
        image_id=data["image_id"],
        image_path=data.get("image_path", ""),
        image_hash=data.get("image_hash", ""),
        page_no=data.get("page_no"),
        bbox=_bbox_from_dict(data.get("bbox")),
        caption=data.get("caption", ""),
        ocr_text=data.get("ocr_text", ""),
        ocr_confidence=data.get("ocr_confidence"),
        vision_description=data.get("vision_description", ""),
        vision_model=data.get("vision_model", ""),
        related_section=list(data.get("related_section", [])),
        is_decorative=bool(data.get("is_decorative", False)),
        extraction_status=data.get("extraction_status", "ok"),
    )


def _metadata_to_dict(metadata: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in metadata.items():
        if isinstance(value, TableBlock):
            out[TABLE_KEY] = _table_to_dict(value)
        elif isinstance(value, ImageBlock):
            out[IMAGE_KEY] = _image_to_dict(value)
        else:
            try:
                json.dumps(value, ensure_ascii=False)
                out[key] = value
            except TypeError:
                out[key] = str(value)
    return out


def _metadata_from_dict(data: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in data.items():
        if key == TABLE_KEY and isinstance(value, dict):
            out[key] = _table_from_dict(value)
        elif key == IMAGE_KEY and isinstance(value, dict):
            out[key] = _image_from_dict(value)
        else:
            out[key] = value
    return out


def block_to_dict(block: DocumentBlock) -> dict[str, Any]:
    return {
        "block_id": block.block_id,
        "document_id": block.document_id,
        "page_no": block.page_no,
        "block_type": block.block_type,
        "text": block.text,
        "bbox": _bbox_to_dict(block.bbox),
        "section_path": block.section_path,
        "reading_order": block.reading_order,
        "parent_block_id": block.parent_block_id,
        "source_location": block.source_location,
        "extraction_status": block.extraction_status,
        "confidence": block.confidence,
        "metadata": _metadata_to_dict(block.metadata),
    }


def block_from_dict(data: dict[str, Any]) -> DocumentBlock:
    return DocumentBlock(
        block_id=data["block_id"],
        document_id=data["document_id"],
        page_no=data.get("page_no"),
        block_type=data.get("block_type", "paragraph"),
        text=data.get("text", ""),
        bbox=_bbox_from_dict(data.get("bbox")),
        section_path=list(data.get("section_path", [])),
        reading_order=int(data.get("reading_order", 0)),
        parent_block_id=data.get("parent_block_id"),
        source_location=dict(data.get("source_location", {})),
        extraction_status=data.get("extraction_status", "ok"),
        confidence=data.get("confidence"),
        metadata=_metadata_from_dict(data.get("metadata", {})),
    )


def to_dict(ir: DocumentIR) -> dict[str, Any]:
    return {
        "document_id": ir.document_id,
        "filename": ir.filename,
        "file_type": ir.file_type,
        "page_count": ir.page_count,
        "parser_name": ir.parser_name,
        "parser_version": ir.parser_version,
        "ir_version": ir.ir_version,
        "content_hash": ir.content_hash,
        "blocks": [block_to_dict(block) for block in ir.blocks],
        "warnings": ir.warnings,
        "stats": ir.stats,
    }


def from_dict(data: dict[str, Any]) -> DocumentIR:
    return DocumentIR(
        document_id=data["document_id"],
        filename=data.get("filename", ""),
        file_type=data.get("file_type", ""),
        page_count=int(data.get("page_count", 1)),
        parser_name=data.get("parser_name", ""),
        parser_version=data.get("parser_version", ""),
        ir_version=data.get("ir_version", ""),
        content_hash=data.get("content_hash", ""),
        blocks=[block_from_dict(item) for item in data.get("blocks", [])],
        warnings=list(data.get("warnings", [])),
        stats=dict(data.get("stats", {})),
    )


def to_json(ir: DocumentIR, *, indent: int | None = 2) -> str:
    return json.dumps(to_dict(ir), ensure_ascii=False, indent=indent)


def from_json(raw: str) -> DocumentIR:
    return from_dict(json.loads(raw))


def dump_to_path(ir: DocumentIR, path: str | Path) -> Path:
    """把 IR 落盘为 JSON（调用方负责目录存在性）。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(to_json(ir), encoding="utf-8")
    return target


def load_from_path(path: str | Path) -> DocumentIR:
    return from_json(Path(path).read_text(encoding="utf-8"))
