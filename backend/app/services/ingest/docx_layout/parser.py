"""DOCX 结构化解析（B6）：按文档流顺序保留标题层级、列表、表格、图片、页眉页脚。

与旧 `parsers._parse_docx` 的区别：
- 旧：所有段落塞进一个 block，标题只用来"截断缓冲"，层级丢失；
- 新：标题还原为 `title` 块并维护 `section_path`，表格按出现位置插入，列表单独成块。

DOCX 没有真实分页，`page_no` 一律为 None，并写 `page_reason`（不伪造第 1 页）。
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from app.services.ingest.ir.schema import (
    DocumentBlock,
    DocumentIR,
    ImageBlock,
    make_block_id,
)
from app.services.ingest.tables.docx_tables import build_table_block

PARSER_NAME = "docx_layout"
PARSER_VERSION = "2.0.0"
PAGE_REASON = "no_real_pagination"
_HEADING = re.compile(r"^(?:heading|标题)\s*([1-9])$", re.IGNORECASE)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _heading_level(paragraph) -> int | None:  # noqa: ANN001
    name = (paragraph.style.name or "").strip() if paragraph.style is not None else ""
    match = _HEADING.match(name)
    if match:
        return int(match.group(1))
    p_pr = paragraph._p.pPr
    if p_pr is not None and p_pr.outlineLvl is not None and p_pr.outlineLvl.val is not None:
        try:
            return min(int(p_pr.outlineLvl.val) + 1, 9)
        except (TypeError, ValueError):
            return None
    return None


def _is_list(paragraph) -> bool:  # noqa: ANN001
    p_pr = paragraph._p.pPr
    if p_pr is not None and p_pr.numPr is not None:
        return True
    name = (paragraph.style.name or "").lower() if paragraph.style is not None else ""
    return name.startswith(("list", "列表"))


def parse_docx_layout(
    path: str | Path,
    document_id: str,
    *,
    image_sink=None,
) -> DocumentIR:
    from docx import Document
    from docx.oxml.ns import qn
    from docx.text.paragraph import Paragraph

    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"文件不存在：{file_path}")

    document = Document(str(file_path))
    warnings: list[str] = []
    blocks: list[DocumentBlock] = []
    counters: dict[str, int] = {}
    section_stack: list[str] = []
    stats = {"headings": 0, "paragraphs": 0, "lists": 0, "tables": 0, "images": 0, "headers": 0}
    order = 0
    pending: list[str] = []

    def next_id(block_type: str) -> str:
        counters[block_type] = counters.get(block_type, 0) + 1
        return make_block_id(document_id, None, block_type, counters[block_type])

    def flush() -> None:
        nonlocal pending, order
        if not pending:
            return
        order += 1
        blocks.append(
            DocumentBlock(
                block_id=next_id("paragraph"),
                document_id=document_id,
                page_no=None,
                block_type="paragraph",
                text="\n".join(pending),
                section_path=list(section_stack),
                reading_order=order,
                source_location={"page_reason": PAGE_REASON, "kind": "paragraph_group"},
            )
        )
        stats["paragraphs"] += 1
        pending = []

    # 页眉页脚：按文本去重后统一放在文档开头
    seen_header_text: set[str] = set()
    for section in document.sections:
        for container, block_type in ((section.header, "header"), (section.footer, "footer")):
            for paragraph in getattr(container, "paragraphs", []):
                text = paragraph.text.strip()
                if not text or text in seen_header_text:
                    continue
                seen_header_text.add(text)
                order += 1
                blocks.append(
                    DocumentBlock(
                        block_id=next_id(block_type),
                        document_id=document_id,
                        page_no=None,
                        block_type=block_type,
                        text=text,
                        reading_order=order,
                        source_location={"page_reason": PAGE_REASON, "repeated": True},
                    )
                )
                stats["headers"] += 1

    body = document.element.body
    for child in body.iterchildren():
        if child.tag == qn("w:p"):
            paragraph = Paragraph(child, document)
            text = paragraph.text.strip()
            if not text:
                continue

            level = _heading_level(paragraph)
            if level is not None:
                flush()
                order += 1
                blocks.append(
                    DocumentBlock(
                        block_id=next_id("title"),
                        document_id=document_id,
                        page_no=None,
                        block_type="title",
                        text=text,
                        section_path=section_stack[: level - 1],
                        reading_order=order,
                        source_location={
                            "page_reason": PAGE_REASON,
                            "level": level,
                            "style": paragraph.style.name if paragraph.style is not None else "",
                        },
                    )
                )
                section_stack = section_stack[: level - 1] + [text]
                stats["headings"] += 1
                continue

            if _is_list(paragraph):
                flush()
                order += 1
                blocks.append(
                    DocumentBlock(
                        block_id=next_id("list"),
                        document_id=document_id,
                        page_no=None,
                        block_type="list",
                        text=text,
                        section_path=list(section_stack),
                        reading_order=order,
                        source_location={"page_reason": PAGE_REASON, "kind": "list_item"},
                    )
                )
                stats["lists"] += 1
                continue

            pending.append(text)

        elif child.tag == qn("w:tbl"):
            flush()
            table_id = next_id("table")
            table = build_table_block(child, table_id=table_id, page_no=None)
            if table is None:
                warnings.append("存在无法还原结构的空表格，已跳过")
                continue
            order += 1
            rendered = "\n".join(" | ".join(row) for row in [*table.headers, *table.rows])
            blocks.append(
                DocumentBlock(
                    block_id=table_id,
                    document_id=document_id,
                    page_no=None,
                    block_type="table",
                    text=rendered,
                    section_path=list(section_stack),
                    reading_order=order,
                    source_location={
                        "page_reason": PAGE_REASON,
                        "table_confidence": table.structure_confidence,
                    },
                    confidence=table.structure_confidence,
                    metadata={"table": table},
                )
            )
            stats["tables"] += 1

    flush()

    # 图片：位置信息不可靠，统一放末尾并如实标注
    for rel in document.part.rels.values():
        if "image" not in rel.reltype:
            continue
        try:
            data = rel.target_part.blob
            suffix = (rel.target_part.partname.ext or "png").lstrip(".")
        except Exception:  # noqa: BLE001
            continue
        if not data:
            continue
        stored = ""
        if image_sink is not None:
            try:
                stored = image_sink(data, suffix)
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"图片落盘失败：{type(exc).__name__}")
        else:
            warnings.append("图片未落盘（未提供 image_sink）")
        order += 1
        block_id = next_id("image")
        blocks.append(
            DocumentBlock(
                block_id=block_id,
                document_id=document_id,
                page_no=None,
                block_type="image",
                text="",
                reading_order=order,
                source_location={"page_reason": PAGE_REASON, "position": "unreliable"},
                metadata={
                    "image": ImageBlock(
                        image_id=block_id,
                        image_path=stored,
                        image_hash=_sha256(data),
                        page_no=None,
                        extraction_status="ok" if stored else "partial",
                    )
                },
            )
        )
        stats["images"] += 1

    return DocumentIR(
        document_id=document_id,
        filename=file_path.name,
        file_type="docx",
        page_count=1,
        parser_name=PARSER_NAME,
        parser_version=PARSER_VERSION,
        content_hash=_sha256(file_path.read_bytes()),
        blocks=blocks,
        warnings=warnings,
        stats=stats,
    )


class DocxLayoutParser:
    name = PARSER_NAME
    version = PARSER_VERSION
    file_types = frozenset({"docx"})

    def supports(self, file_type: str) -> bool:
        return file_type.lower().lstrip(".") in self.file_types

    def parse(self, path, document_id: str, *, image_sink=None, **_: object) -> DocumentIR:
        return parse_docx_layout(path, document_id, image_sink=image_sink)
