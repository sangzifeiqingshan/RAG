"""PPTX 结构化解析（B6）：以"页"为单位，保留形状位置、类型、备注。

与旧 `parsers._parse_pptx` 的区别：
- 旧：整页文本拼成一串，表格转 Markdown 混在文本里，没有 bbox、没有备注；
- 新：每个形状独立成块，带 bbox / 类型 / 阅读顺序，表格结构化，备注单独成块。

坐标：python-pptx 用 EMU，统一换算成 pt 写入 IR。
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from app.services.ingest.ir.schema import (
    BBox,
    DocumentBlock,
    DocumentIR,
    ImageBlock,
    TableBlock,
    TableCell,
    make_block_id,
)

PARSER_NAME = "pptx_layout"
PARSER_VERSION = "2.0.0"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _pt(value) -> float | None:  # noqa: ANN001
    if value is None:
        return None
    from pptx.util import Emu

    return round(Emu(int(value)).pt, 2)


def _bbox(shape, page_w: float, page_h: float) -> BBox | None:  # noqa: ANN001
    left, top = _pt(shape.left), _pt(shape.top)
    width, height = _pt(shape.width), _pt(shape.height)
    if None in (left, top, width, height):
        return None
    return BBox(
        x0=left,
        y0=top,
        x1=left + width,
        y1=top + height,
        page_width=page_w,
        page_height=page_h,
    )


def _pptx_table(shape, table_id: str, slide_no: int, bbox: BBox | None) -> TableBlock | None:  # noqa: ANN001
    table = shape.table
    rows: list[list[str]] = []
    for row in table.rows:
        rows.append([(cell.text or "").strip() for cell in row.cells])
    rows = [row for row in rows if any(cell for cell in row)]
    if len(rows) < 2:
        return None
    width = max(len(row) for row in rows)
    rows = [row + [""] * (width - len(row)) for row in rows]
    cells = [
        TableCell(row=row_index, col=col_index, text=value, is_header=row_index == 0)
        for row_index, row in enumerate(rows)
        for col_index, value in enumerate(row)
    ]
    return TableBlock(
        table_id=table_id,
        page_no=slide_no,
        headers=[rows[0]],
        rows=rows[1:],
        cells=cells,
        bbox=bbox,
        structure_confidence=0.75,
    )


def parse_pptx_layout(
    path: str | Path,
    document_id: str,
    *,
    image_sink=None,
) -> DocumentIR:
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"文件不存在：{file_path}")

    presentation = Presentation(str(file_path))
    page_w = _pt(presentation.slide_width) or 0.0
    page_h = _pt(presentation.slide_height) or 0.0

    blocks: list[DocumentBlock] = []
    warnings: list[str] = []
    counters: dict[tuple[int, str], int] = {}
    stats = {"slides": 0, "titles": 0, "paragraphs": 0, "lists": 0, "tables": 0,
             "images": 0, "charts": 0, "notes": 0}

    def next_id(slide_no: int, block_type: str) -> str:
        key = (slide_no, block_type)
        counters[key] = counters.get(key, 0) + 1
        return make_block_id(document_id, slide_no, block_type, counters[key])

    for slide_no, slide in enumerate(presentation.slides, start=1):
        stats["slides"] = slide_no
        title_shape = slide.shapes.title
        # python-pptx 每次取 title 都是新对象，不能用 `is` 比较；用 shape_id 认
        title_id = getattr(title_shape, "shape_id", None) if title_shape is not None else None
        title_text = ""
        if title_shape is not None and getattr(title_shape, "has_text_frame", False):
            title_text = (title_shape.text_frame.text or "").strip()
        section_path = [title_text] if title_text else []

        shapes = sorted(
            slide.shapes,
            key=lambda item: (_pt(item.top) or 0.0, _pt(item.left) or 0.0),
        )
        for order, shape in enumerate(shapes, start=1):
            bbox = _bbox(shape, page_w, page_h)
            source = {"shape_id": getattr(shape, "shape_id", None), "order": order}
            text = ""
            if getattr(shape, "has_text_frame", False):
                text = (shape.text_frame.text or "").strip()

            if title_id is not None and getattr(shape, "shape_id", None) == title_id and text:
                blocks.append(
                    DocumentBlock(
                        block_id=next_id(slide_no, "title"),
                        document_id=document_id,
                        page_no=slide_no,
                        block_type="title",
                        text=text,
                        bbox=bbox,
                        section_path=[],
                        reading_order=order,
                        source_location={**source, "level": 1},
                    )
                )
                stats["titles"] += 1
                continue

            if getattr(shape, "has_table", False):
                table_id = next_id(slide_no, "table")
                table = _pptx_table(shape, table_id, slide_no, bbox)
                if table is None:
                    warnings.append(f"第 {slide_no} 页存在无法还原的表格，已跳过")
                    continue
                rendered = "\n".join(" | ".join(row) for row in [*table.headers, *table.rows])
                blocks.append(
                    DocumentBlock(
                        block_id=table_id,
                        document_id=document_id,
                        page_no=slide_no,
                        block_type="table",
                        text=rendered,
                        bbox=bbox,
                        section_path=list(section_path),
                        reading_order=order,
                        source_location={**source, "table_confidence": 0.75},
                        confidence=0.75,
                        metadata={"table": table},
                    )
                )
                stats["tables"] += 1
                continue

            if getattr(shape, "has_chart", False):
                chart = shape.chart
                blocks.append(
                    DocumentBlock(
                        block_id=next_id(slide_no, "figure"),
                        document_id=document_id,
                        page_no=slide_no,
                        block_type="figure",
                        text=f"图表（{getattr(chart, 'chart_type', 'unknown')}）",
                        bbox=bbox,
                        section_path=list(section_path),
                        reading_order=order,
                        source_location={**source, "kind": "chart"},
                    )
                )
                stats["charts"] += 1
                continue

            if shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                try:
                    data = shape.image.blob
                    suffix = (shape.image.ext or "png").lstrip(".")
                except Exception:  # noqa: BLE001
                    warnings.append(f"第 {slide_no} 页图片无法抽取，已跳过")
                    continue
                stored = ""
                if image_sink is not None:
                    try:
                        stored = image_sink(data, suffix)
                    except Exception as exc:  # noqa: BLE001
                        warnings.append(f"第 {slide_no} 页图片落盘失败：{type(exc).__name__}")
                else:
                    warnings.append("图片未落盘（未提供 image_sink）")
                block_id = next_id(slide_no, "image")
                blocks.append(
                    DocumentBlock(
                        block_id=block_id,
                        document_id=document_id,
                        page_no=slide_no,
                        block_type="image",
                        text="",
                        bbox=bbox,
                        section_path=list(section_path),
                        reading_order=order,
                        source_location={**source, "kind": "picture"},
                        metadata={
                            "image": ImageBlock(
                                image_id=block_id,
                                image_path=stored,
                                image_hash=_sha256(data),
                                page_no=slide_no,
                                bbox=bbox,
                                extraction_status="ok" if stored else "partial",
                            )
                        },
                    )
                )
                stats["images"] += 1
                continue

            if text:
                block_type = "list" if _looks_like_list(shape) else "paragraph"
                blocks.append(
                    DocumentBlock(
                        block_id=next_id(slide_no, block_type),
                        document_id=document_id,
                        page_no=slide_no,
                        block_type=block_type,
                        text=text,
                        bbox=bbox,
                        section_path=list(section_path),
                        reading_order=order,
                        source_location=source,
                    )
                )
                stats["lists" if block_type == "list" else "paragraphs"] += 1

        notes_text = _notes_text(slide)
        if notes_text:
            blocks.append(
                DocumentBlock(
                    block_id=next_id(slide_no, "paragraph"),
                    document_id=document_id,
                    page_no=slide_no,
                    block_type="paragraph",
                    text=notes_text,
                    section_path=list(section_path),
                    reading_order=len(slide.shapes) + 1,
                    source_location={"kind": "notes"},
                    metadata={"notes": True},
                )
            )
            stats["notes"] += 1

    return DocumentIR(
        document_id=document_id,
        filename=file_path.name,
        file_type="pptx",
        page_count=max(stats["slides"], 1),
        parser_name=PARSER_NAME,
        parser_version=PARSER_VERSION,
        content_hash=_sha256(file_path.read_bytes()),
        blocks=blocks,
        warnings=warnings,
        stats=stats,
    )


def _looks_like_list(shape) -> bool:  # noqa: ANN001
    if not getattr(shape, "has_text_frame", False):
        return False
    paragraphs = list(shape.text_frame.paragraphs)
    if len(paragraphs) < 2:
        return False
    return any(getattr(paragraph, "level", 0) for paragraph in paragraphs)


def _notes_text(slide) -> str:  # noqa: ANN001
    try:
        if not slide.has_notes_slide:
            return ""
        frame = slide.notes_slide.notes_text_frame
        return (frame.text or "").strip() if frame is not None else ""
    except Exception:  # noqa: BLE001
        return ""


class PptxLayoutParser:
    name = PARSER_NAME
    version = PARSER_VERSION
    file_types = frozenset({"pptx"})

    def supports(self, file_type: str) -> bool:
        return file_type.lower().lstrip(".") in self.file_types

    def parse(self, path, document_id: str, *, image_sink=None, **_: object) -> DocumentIR:
        return parse_pptx_layout(path, document_id, image_sink=image_sink)
