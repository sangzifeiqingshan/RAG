"""PDF 布局解析器：输出带 bbox / 块类型 / 阅读顺序 / 章节路径的 DocumentIR。

与旧 `parsers._parse_pdf` 的区别：
- 旧：`get_text("text")` → 一页一个纯文本块；
- 新：`get_text("dict")` → 行级 bbox/字号/粗体 → 分类、排序、合并段落、去页眉页脚。

不做表格结构提取（B5），不生成图片描述（B7），保证本批范围可控。
"""

from __future__ import annotations

import hashlib
import re
import statistics
from pathlib import Path

from app.services.ingest.ir.schema import (
    BBox,
    DocumentBlock,
    DocumentIR,
    ImageBlock,
    make_block_id,
)
from app.services.ingest.pdf_layout.lines import (
    LayoutLine,
    LayoutOptions,
    classify_line,
    count_repeated,
    order_lines,
)
from app.services.ingest.tables.pdf_tables import extract_pdf_tables

PARSER_NAME = "pdf_layout"
PARSER_VERSION = "2.0.0"

# 一页文本少于该字符数，视为"可能是扫描页"，交给 OCR 判定
OCR_MIN_CHARS = 20

# 纯页码行（"3" / "- 3 -" / "第 3 页"）：无论是否跨页重复都丢弃
_PAGE_NUMBER = re.compile(r"^[-—\s]*(?:第\s*)?\d{1,4}(?:\s*页)?[-—\s]*$")


def _assert_pdf_magic(path: Path) -> None:
    """后缀可以是 .pdf，但内容不是 PDF 时必须拒绝（不做"静默成功"）。"""
    with path.open("rb") as handle:
        head = handle.read(5)
    if head != b"%PDF-":
        raise ValueError(f"不是有效的 PDF 文件：{path.name}")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _extract_lines(page, page_no: int, options: LayoutOptions) -> list[LayoutLine]:
    """从页面 span 聚合成行；跳过空白行。"""
    payload = page.get_text("dict")
    lines: list[LayoutLine] = []
    for block_index, block in enumerate(payload.get("blocks", [])):
        if block.get("type") != 0:  # 0=文本块
            continue
        for line in block.get("lines", []):
            spans = line.get("spans") or []
            text = "".join(span.get("text", "") for span in spans)
            if not text.strip():
                continue
            sizes = [float(span.get("size", 0)) for span in spans if span.get("text", "").strip()]
            fonts = [str(span.get("font", "")) for span in spans]
            lines.append(
                LayoutLine(
                    text=text,
                    bbox=tuple(line.get("bbox", (0, 0, 0, 0))),  # type: ignore[arg-type]
                    size=max(sizes) if sizes else 0.0,
                    bold=any("bold" in font.lower() or "heavy" in font.lower() for font in fonts),
                    page_no=page_no,
                    block_no=block_index,
                )
            )
    return lines


def _body_size(lines: list[LayoutLine]) -> float:
    """按字符数加权的中位字号，作为"正文基准"。"""
    weighted: list[float] = []
    for line in lines:
        weighted.extend([line.size] * max(len(line.text), 1))
    return statistics.median(weighted) if weighted else 10.0


def _title_levels(titles: list[LayoutLine]) -> dict[float, int]:
    """字号 -> 标题级别：最大的三级分别为 1/2/3 级。"""
    sizes = sorted({round(line.size, 1) for line in titles}, reverse=True)
    return {size: min(index + 1, 3) for index, size in enumerate(sizes)}


def _merge_kind(block_type: str) -> bool:
    return block_type in {"paragraph", "list"}


def parse_pdf_layout(
    path: str | Path,
    document_id: str,
    *,
    image_sink=None,
    ocr_service=None,
    options: LayoutOptions | None = None,
) -> DocumentIR:
    """解析 PDF 为 DocumentIR。异常页会被跳过并记 warning，不整篇失败。"""
    import pymupdf

    options = options or LayoutOptions()
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"文件不存在：{file_path}")
    _assert_pdf_magic(file_path)
    warnings: list[str] = []
    blocks: list[DocumentBlock] = []
    counters: dict[tuple[int | None, str], int] = {}
    section_stack: list[str] = []
    stats = {
        "pages": 0,
        "lines": 0,
        "dropped_template_lines": 0,
        "images": 0,
        "skipped_pages": 0,
        "ocr_pages": 0,
        "scanned_pages_without_ocr": 0,
        "ocr_low_confidence_lines": 0,
        "tables": 0,
        "table_text_blocks_replaced": 0,
    }

    with pymupdf.open(file_path) as doc:
        pages_lines: dict[int, list[LayoutLine]] = {}
        page_dims: dict[int, tuple[float, float]] = {}

        for page_index, page in enumerate(doc, start=1):
            try:
                lines = _extract_lines(page, page_index, options)
            except Exception as exc:  # noqa: BLE001 - 单页失败不影响整篇
                warnings.append(f"第 {page_index} 页文本提取失败：{type(exc).__name__}")
                stats["skipped_pages"] += 1
                continue
            pages_lines[page_index] = lines
            page_dims[page_index] = (float(page.rect.width), float(page.rect.height))
            stats["pages"] = page_index
            stats["lines"] += len(lines)

        # 跨页重复文本（页眉/页脚/水印）判定
        repeated = count_repeated(pages_lines) if len(pages_lines) >= options.repeat_min_pages else set()

        for page_index in sorted(pages_lines):
            lines = pages_lines[page_index]
            page_width, page_height = page_dims[page_index]
            body = _body_size(lines)

            kept: list[LayoutLine] = []
            for line in lines:
                block_type = classify_line(
                    line, page_height=page_height, body_size=body, options=options
                )
                line.metadata["classified"] = block_type
                if block_type in {"header", "footer"}:
                    # 只丢"模板"内容：跨页重复的，或纯页码行；其余保留为 header/footer 块
                    if _normalized_key(line.text) in repeated or _PAGE_NUMBER.match(
                        line.text.strip()
                    ):
                        stats["dropped_template_lines"] += 1
                        continue
                kept.append(line)

            ordered = order_lines(kept, page_width, options)

            # 扫描页/混合页分流：文本过少就交给 OCR，失败不阻断整篇
            text_chars = sum(len(line.text.strip()) for line in ordered)
            if text_chars < OCR_MIN_CHARS:
                ocr_blocks = _try_ocr_page(
                    doc,
                    page_index,
                    page_width,
                    page_height,
                    document_id,
                    counters,
                    section_stack,
                    ocr_service,
                    warnings,
                    stats,
                )
                if ocr_blocks:
                    blocks.extend(ocr_blocks)
                    continue

            titles = [line for line in ordered if line.metadata.get("classified") == "title"]
            levels = _title_levels(titles)

            pending: LayoutLine | None = None
            pending_text: list[str] = []

            def flush(_page=page_index, _w=page_width, _h=page_height) -> None:
                nonlocal pending, pending_text
                if pending is None:
                    return
                block_type = pending.metadata.get("classified", "paragraph")
                block_type = "list" if block_type == "list" else "paragraph"
                block_id = _next_id(counters, document_id, _page, block_type)
                blocks.append(
                    DocumentBlock(
                        block_id=block_id,
                        document_id=document_id,
                        page_no=_page,
                        block_type=block_type,
                        text="\n".join(pending_text),
                        bbox=_to_bbox(pending.bbox, _w, _h),
                        section_path=list(section_stack),
                        reading_order=pending.order,
                        source_location={
                            "font_size": round(pending.size, 1),
                            "bold": pending.bold,
                            "page_width": _w,
                            "page_height": _h,
                        },
                    )
                )
                pending = None
                pending_text = []

            for line in ordered:
                block_type = line.metadata.get("classified", "paragraph")
                if block_type == "title":
                    flush()
                    level = levels.get(round(line.size, 1), 1)
                    while len(section_stack) >= level:
                        section_stack.pop()
                    block_id = _next_id(counters, document_id, page_index, "title")
                    blocks.append(
                        DocumentBlock(
                            block_id=block_id,
                            document_id=document_id,
                            page_no=page_index,
                            block_type="title",
                            text=line.text.strip(),
                            bbox=_to_bbox(line.bbox, page_width, page_height),
                            section_path=list(section_stack),
                            reading_order=line.order,
                            source_location={
                                "font_size": round(line.size, 1),
                                "level": level,
                                "bold": line.bold,
                            },
                        )
                    )
                    section_stack.append(line.text.strip())
                    continue

                if pending is not None:
                    same_column = pending.column == line.column
                    gap = line.bbox[1] - pending.bbox[3]
                    contiguous = 0 <= gap <= pending.height * options.paragraph_gap_ratio
                    if _merge_kind(block_type) and same_column and contiguous:
                        pending_text.append(line.text)
                        pending.bbox = (
                            min(pending.bbox[0], line.bbox[0]),
                            pending.bbox[1],
                            max(pending.bbox[2], line.bbox[2]),
                            max(pending.bbox[3], line.bbox[3]),
                        )
                        continue
                    flush()

                if not _merge_kind(block_type):
                    block_id = _next_id(counters, document_id, page_index, block_type)
                    blocks.append(
                        DocumentBlock(
                            block_id=block_id,
                            document_id=document_id,
                            page_no=page_index,
                            block_type=block_type,
                            text=line.text,
                            bbox=_to_bbox(line.bbox, page_width, page_height),
                            section_path=list(section_stack),
                            reading_order=line.order,
                        )
                    )
                    continue

                pending = line
                pending_text = [line.text]

            flush()

            # 图片：与文本同页，按 rect 记录位置
            try:
                _collect_images(
                    doc, page_index, page_width, page_height, document_id, counters,
                    blocks, image_sink, warnings, stats,
                )
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"第 {page_index} 页图片提取失败：{type(exc).__name__}")

            if options.extract_tables:
                _attach_tables(
                    doc,
                    page_index,
                    page_width,
                    page_height,
                    document_id,
                    counters,
                    section_stack,
                    blocks,
                    stats,
                )

        page_count = doc.page_count

    return DocumentIR(
        document_id=document_id,
        filename=file_path.name,
        file_type="pdf",
        page_count=max(page_count, 1),
        parser_name=PARSER_NAME,
        parser_version=PARSER_VERSION,
        content_hash=_file_hash(file_path),
        blocks=blocks,
        warnings=warnings,
        stats=stats,
    )






def _inside(box: BBox, container: BBox) -> bool:
    """判断块中心是否落在表格框内（用于去掉被表格"吃掉"的重复文本）。"""
    cx = (box.x0 + box.x1) / 2
    cy = (box.y0 + box.y1) / 2
    return container.x0 <= cx <= container.x1 and container.y0 <= cy <= container.y1


def _attach_tables(
    doc,
    page_index: int,
    page_width: float,
    page_height: float,
    document_id: str,
    counters: dict,
    section_stack: list[str],
    blocks: list[DocumentBlock],
    stats: dict,
) -> None:
    """抽取本页表格，并把落在表格区域内的段落块替换为结构化的表格块。"""
    page = doc[page_index - 1]
    tables = extract_pdf_tables(
        page,
        page_index,
        document_id=document_id,
        page_width=page_width,
        page_height=page_height,
    )
    if not tables:
        return

    boxes = [table.bbox for table in tables if table.bbox is not None]
    if boxes:
        kept: list[DocumentBlock] = []
        removed = 0
        for block in blocks:
            if (
                block.page_no == page_index
                and block.bbox is not None
                and any(_inside(block.bbox, box) for box in boxes)
            ):
                removed += 1
                continue
            kept.append(block)
        if removed:
            blocks[:] = kept
            stats["table_text_blocks_replaced"] += removed

    for table in tables:
        block_id = _next_id(counters, document_id, page_index, "table")
        rendered = "\n".join(" | ".join(row) for row in [*table.headers, *table.rows])
        blocks.append(
            DocumentBlock(
                block_id=block_id,
                document_id=document_id,
                page_no=page_index,
                block_type="table",
                text=rendered,
                bbox=table.bbox,
                section_path=list(section_stack),
                reading_order=0,
                source_location={
                    "table_confidence": table.structure_confidence,
                    "page_width": page_width,
                    "page_height": page_height,
                },
                confidence=table.structure_confidence,
                metadata={"table": table},
            )
        )
        stats["tables"] += 1


def _try_ocr_page(
    doc,
    page_index: int,
    page_width: float,
    page_height: float,
    document_id: str,
    counters: dict,
    section_stack: list[str],
    ocr_service,
    warnings: list[str],
    stats: dict,
) -> list[DocumentBlock]:
    """对疑似扫描页做 OCR；任何失败都降级为警告，不抛异常。"""
    if ocr_service is None:
        warnings.append(f"第 {page_index} 页疑似扫描件，未启用 OCR（内容可能缺失）")
        stats["scanned_pages_without_ocr"] += 1
        return []
    if not ocr_service.is_available():
        warnings.append(f"第 {page_index} 页疑似扫描件，OCR 引擎不可用")
        stats["scanned_pages_without_ocr"] += 1
        return []

    page = doc[page_index - 1]
    try:
        result = ocr_service.ocr_page(page)
    except Exception as exc:  # noqa: BLE001 - OCR 失败不阻断整篇
        warnings.append(f"第 {page_index} 页 OCR 失败：{type(exc).__name__}")
        stats["scanned_pages_without_ocr"] += 1
        return []

    lines = [line for line in result.lines if line.text.strip()]
    if not lines:
        warnings.append(f"第 {page_index} 页 OCR 未识别出文本")
        stats["scanned_pages_without_ocr"] += 1
        return []

    stats["ocr_pages"] += 1
    stats["ocr_low_confidence_lines"] += len(result.low_confidence_lines())

    # 相邻行合并成段：纵向间隔小于行高 1.6 倍视为同段
    groups: list[list] = []
    for line in sorted(lines, key=lambda item: (round(item.bbox[1], 1), item.bbox[0])):
        if groups:
            last = groups[-1][-1]
            gap = line.bbox[1] - last.bbox[3]
            height = max(last.bbox[3] - last.bbox[1], 1.0)
            if 0 <= gap <= height * 1.6:
                groups[-1].append(line)
                continue
        groups.append([line])

    blocks: list[DocumentBlock] = []
    for order, group in enumerate(groups, start=1):
        bbox = (
            min(line.bbox[0] for line in group),
            min(line.bbox[1] for line in group),
            max(line.bbox[2] for line in group),
            max(line.bbox[3] for line in group),
        )
        confidence = sum(line.confidence for line in group) / len(group)
        block_id = _next_id(counters, document_id, page_index, "paragraph")
        blocks.append(
            DocumentBlock(
                block_id=block_id,
                document_id=document_id,
                page_no=page_index,
                block_type="paragraph",
                text="\n".join(line.text for line in group),
                bbox=_to_bbox(bbox, page_width, page_height),
                section_path=list(section_stack),
                reading_order=order,
                source_location={
                    "ocr": True,
                    "ocr_provider": result.provider,
                    "ocr_confidence": round(confidence, 3),
                    "page_reason": "scanned_page",
                },
                confidence=round(confidence, 3),
                extraction_status="ok" if confidence >= 0.6 else "partial",
            )
        )
    return blocks


def _normalized_key(text: str) -> str:
    import re

    return re.sub(r"\d+", "#", re.sub(r"\s+", "", text)).strip()


def _next_id(
    counters: dict[tuple[int | None, str], int], document_id: str, page_no: int, block_type: str
) -> str:
    key = (page_no, block_type)
    counters[key] = counters.get(key, 0) + 1
    return make_block_id(document_id, page_no, block_type, counters[key])


def _to_bbox(bbox, page_width: float, page_height: float) -> BBox:
    x0, y0, x1, y1 = bbox
    return BBox(
        x0=float(x0),
        y0=float(y0),
        x1=float(x1),
        y1=float(y1),
        page_width=page_width,
        page_height=page_height,
    )


def _file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _collect_images(
    doc,
    page_index: int,
    page_width: float,
    page_height: float,
    document_id: str,
    counters: dict,
    blocks: list[DocumentBlock],
    image_sink,
    warnings: list[str],
    stats: dict,
) -> None:
    page = doc[page_index - 1]
    seen: set[int] = set()
    for item in page.get_images(full=True):
        xref = int(item[0])
        if xref in seen:
            continue
        seen.add(xref)
        try:
            info = doc.extract_image(xref)
        except Exception:  # noqa: BLE001
            warnings.append(f"第 {page_index} 页图片 xref={xref} 抽取失败")
            continue
        data = info.get("image") or b""
        suffix = (info.get("ext") or "png").lstrip(".")
        if not data:
            continue
        digest = _sha256(data)
        rects = page.get_image_rects(xref)
        rect = rects[0] if rects else None
        bbox = None
        if rect is not None:
            bbox = BBox(
                x0=float(rect.x0),
                y0=float(rect.y0),
                x1=float(rect.x1),
                y1=float(rect.y1),
                page_width=page_width,
                page_height=page_height,
            )
        stored = ""
        if image_sink is not None:
            try:
                stored = image_sink(data, suffix)
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"第 {page_index} 页图片落盘失败：{type(exc).__name__}")
        else:
            warnings.append(f"第 {page_index} 页图片未落盘（未提供 image_sink）")

        block_id = _next_id(counters, document_id, page_index, "image")
        image = ImageBlock(
            image_id=block_id,
            image_path=stored,
            image_hash=digest,
            page_no=page_index,
            bbox=bbox,
            extraction_status="ok" if stored else "partial",
        )
        blocks.append(
            DocumentBlock(
                block_id=block_id,
                document_id=document_id,
                page_no=page_index,
                block_type="image",
                text="",
                bbox=bbox,
                reading_order=0,
                metadata={"image": image},
            )
        )
        stats["images"] += 1


class PdfLayoutParser:
    """统一解析器形态（供后续 B6 的 parser registry 使用）。"""

    name = PARSER_NAME
    version = PARSER_VERSION
    file_types = frozenset({"pdf"})

    def supports(self, file_type: str) -> bool:
        return file_type.lower().lstrip(".") in self.file_types

    def parse(
        self,
        path: str | Path,
        document_id: str,
        *,
        image_sink=None,
        ocr_service=None,
        options: LayoutOptions | None = None,
    ) -> DocumentIR:
        return parse_pdf_layout(
            path,
            document_id,
            image_sink=image_sink,
            ocr_service=ocr_service,
            options=options,
        )
