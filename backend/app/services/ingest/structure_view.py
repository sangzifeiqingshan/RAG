"""结构预览视图模型（B10）：把 IR 整理成前端可直接渲染的 JSON。

不读数据库、不读文件——只吃内存里的 `DocumentIR`，所以可单测。
前端三个 tab 对应三块：
- 结构树：`sections[].blocks[]`
- 表格：`blocks[].table`
- 图片：`blocks[].image`
"""

from __future__ import annotations

from app.services.ingest.ir.schema import DocumentBlock, DocumentIR
from app.services.ingest.tables.serializer import table_to_retrieval_text

DEFAULT_PREVIEW = 200


def _bbox(block: DocumentBlock) -> list[float] | None:
    box = block.bbox
    if box is None:
        return None
    return [round(box.x0, 2), round(box.y0, 2), round(box.x1, 2), round(box.y1, 2)]


def _block_view(block: DocumentBlock, *, max_preview: int) -> dict:
    view = {
        "block_id": block.block_id,
        "type": block.block_type,
        "page_no": block.page_no,
        "reading_order": block.reading_order,
        "status": block.extraction_status,
        "bbox": _bbox(block),
        "text_preview": (block.text or "")[:max_preview],
    }

    table = block.table
    if table is not None:
        view["table"] = {
            "table_id": table.table_id,
            "caption": table.caption,
            "headers": table.headers,
            "rows": table.rows,
            "row_count": len(table.rows),
            "col_count": len(table.headers[0]) if table.headers else 0,
            "structure_confidence": table.structure_confidence,
            "retrieval_text": table_to_retrieval_text(
                table, section_path=block.section_path
            ),
        }

    image = block.image
    if image is not None:
        view["image"] = {
            "image_id": image.image_id,
            "image_path": image.image_path,
            "image_hash": image.image_hash,
            "vision_description": image.vision_description,
            "vision_model": image.vision_model,
            "ocr_text": image.ocr_text,
            "ocr_confidence": image.ocr_confidence,
            "is_decorative": image.is_decorative,
        }

    return view


def build_structure_view(ir: DocumentIR, *, max_preview: int = DEFAULT_PREVIEW) -> dict:
    """按标题把块组织成 section 列表；标题前的块归入"文档开头"。"""
    sections: list[dict] = [{"title": "", "path": [], "blocks": []}]

    for block in sorted(
        ir.blocks, key=lambda item: (item.page_no or 0, item.reading_order, item.block_id)
    ):
        if block.block_type == "title":
            sections.append(
                {
                    "title": block.text.strip(),
                    "path": list(block.section_path) + [block.text.strip()],
                    "blocks": [_block_view(block, max_preview=max_preview)],
                }
            )
            continue
        sections[-1]["blocks"].append(_block_view(block, max_preview=max_preview))

    # 去掉完全空白的开头 section
    sections = [item for item in sections if item["title"] or item["blocks"]]

    return {
        "doc_id": ir.document_id,
        "filename": ir.filename,
        "file_type": ir.file_type,
        "page_count": ir.page_count,
        "parser": f"{ir.parser_name}@{ir.parser_version}",
        "ir_version": ir.ir_version,
        "warnings": list(ir.warnings),
        "counts": {
            "sections": len([item for item in sections if item["title"]]),
            "blocks": len(ir.blocks),
            "tables": sum(1 for block in ir.blocks if block.table is not None),
            "images": sum(1 for block in ir.blocks if block.image is not None),
        },
        "sections": sections,
        "stats": ir.stats,
    }


def iter_blocks(view: dict) -> list[dict]:
    """把 sections 里的块摊平，便于前端做"全部块"列表。"""
    blocks: list[dict] = []
    for section in view.get("sections", []):
        blocks.extend(section.get("blocks", []))
    return blocks
