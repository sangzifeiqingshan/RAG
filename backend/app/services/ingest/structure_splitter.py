"""结构感知分块（B8）：以 Document IR 的 block 为最小单元切块。

与旧 `splitter.split_parent_child` 的区别：
- 旧：把整段文本按句末标点打包，表格行会被当超长句切成两半；
- 新：表格整体不拆（超长时按行组分片并**重复表头**），图片单独成块并带章节，
  标题作为"前缀"带进下属正文，超长文本仍复用旧的句子级打包算法。

输出 `StructuredChunk`：在旧 `Chunk` 字段之上带 `block_type / section_path /
table_id / image_id / block_ids`，供索引层通过 dynamic field 写入。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.services.ingest.ir.schema import DocumentIR, TableBlock
from app.services.ingest.splitter import count_tokens, split_parent_child
from app.services.ingest.tables.serializer import table_to_retrieval_text

TABLE_ROWS_PER_CHILD = 12   # 超长表格按行组分片，避免单个 child 过大
IMAGE_PREFIX = "图片"


@dataclass(slots=True)
class StructuredChunk:
    chunk_id: str
    doc_id: str
    chunk_type: str  # parent / child
    text: str
    page_no: int
    block_type: str
    section_path: list[str] = field(default_factory=list)
    parent_id: str | None = None
    char_start: int = 0
    char_end: int = 0
    token_count: int = 0
    block_ids: list[str] = field(default_factory=list)
    table_id: str | None = None
    image_id: str | None = None

    def extra(self) -> dict:
        """写入 Milvus dynamic field 的附加字段。"""
        return {
            "block_type": self.block_type,
            "section_path": " > ".join(self.section_path),
            "table_id": self.table_id or "",
            "image_id": self.image_id or "",
        }


def _page_or_zero(page_no: int | None) -> int:
    return int(page_no or 0)


def _table_chunks(
    table: TableBlock,
    *,
    doc_id: str,
    seq: int,
    page_no: int,
    section_path: list[str],
    block_id: str,
    ns: str = "",
) -> list[StructuredChunk]:
    """表格：父块是整表检索文本；超长时按行组分 child，且每个 child 重复表头。"""
    retrieval = table_to_retrieval_text(table, section_path=section_path)
    parent_id = f"{doc_id}#{ns}t{seq}p"
    chunks = [
        StructuredChunk(
            chunk_id=parent_id,
            doc_id=doc_id,
            chunk_type="parent",
            text=retrieval,
            page_no=page_no,
            block_type="table",
            section_path=list(section_path),
            char_start=0,
            char_end=len(retrieval),
            token_count=count_tokens(retrieval),
            block_ids=[block_id],
            table_id=table.table_id,
        )
    ]

    header_lines = [
        line for line in retrieval.splitlines() if line.startswith(("表格主题：", "所属章节：", "表头："))
    ]
    header_text = "\n".join(header_lines)
    rows = table.rows or []
    for group_index in range(0, max(len(rows), 1), TABLE_ROWS_PER_CHILD):
        group = rows[group_index : group_index + TABLE_ROWS_PER_CHILD]
        if not group and group_index > 0:
            break
        body = "\n".join(
            "- " + "，".join(cell for cell in row if str(cell).strip()) for row in group
        )
        text = f"{header_text}\n{body}".strip() or retrieval
        chunks.append(
            StructuredChunk(
                chunk_id=f"{parent_id}c{group_index // TABLE_ROWS_PER_CHILD + 1}",
                doc_id=doc_id,
                chunk_type="child",
                text=text,
                page_no=page_no,
                block_type="table",
                section_path=list(section_path),
                parent_id=parent_id,
                char_start=0,
                char_end=len(text),
                token_count=count_tokens(text),
                block_ids=[block_id],
                table_id=table.table_id,
            )
        )
    return chunks


def _image_chunks(
    block,
    *,
    doc_id: str,
    seq: int,
    page_no: int,
    section_path: list[str],
    ns: str = "",
) -> list[StructuredChunk]:
    image = block.image
    if image is None:
        return []
    parts = [part for part in (image.caption, image.vision_description, image.ocr_text) if part]
    if not parts:
        return []  # 没有可用语义内容，不产生空 chunk
    body = "\n".join(parts)
    prefix = " > ".join(section_path)
    text = f"{IMAGE_PREFIX}（{prefix}）：{body}" if prefix else f"{IMAGE_PREFIX}：{body}"

    parent_id = f"{doc_id}#{ns}i{seq}p"
    base = StructuredChunk(
        chunk_id=parent_id,
        doc_id=doc_id,
        chunk_type="parent",
        text=text,
        page_no=page_no,
        block_type="image",
        section_path=list(section_path),
        char_start=0,
        char_end=len(text),
        token_count=count_tokens(text),
        block_ids=[block.block_id],
        image_id=image.image_id,
    )
    child = StructuredChunk(
        chunk_id=f"{parent_id}c1",
        doc_id=doc_id,
        chunk_type="child",
        text=text,
        page_no=page_no,
        block_type="image",
        section_path=list(section_path),
        parent_id=parent_id,
        char_start=0,
        char_end=len(text),
        token_count=count_tokens(text),
        block_ids=[block.block_id],
        image_id=image.image_id,
    )
    return [base, child]


def split_ir(
    ir: DocumentIR,
    *,
    child_size: int = 300,
    child_overlap: int = 60,
    parent_size: int = 1200,
    min_chunk_chars: int = 80,
    id_namespace: str = "",
) -> list[StructuredChunk]:
    """把 IR 切成 parent/child；表格与图片走独立策略，文本复用旧打包算法。"""
    ns = f"{id_namespace}:" if id_namespace else ""
    blocks = sorted(
        ir.blocks,
        key=lambda item: (_page_or_zero(item.page_no), item.reading_order, item.block_id),
    )

    chunks: list[StructuredChunk] = []
    text_buffer: list[str] = []
    buffer_blocks: list = []
    buffer_page = 0
    buffer_section: list[str] = []
    heading_prefix = ""
    seq = 0

    def flush_text() -> None:
        nonlocal text_buffer, buffer_blocks, heading_prefix, seq, buffer_page, buffer_section
        if not text_buffer:
            heading_prefix = ""
            return
        body = ("\n".join(text_buffer)).strip()
        if heading_prefix:
            body = f"{heading_prefix}\n{body}"
        seq += 1
        legacy = split_parent_child(
            [type("B", (), {"text": body, "page_no": buffer_page})()],
            ir.document_id,
            child_size=child_size,
            child_overlap=child_overlap,
            parent_size=parent_size,
            min_chunk_chars=min_chunk_chars,
        )
        # 旧算法的 chunk_id 是序号型，这里重编号以避免与表格/图片块冲突
        id_map: dict[str, str] = {}
        for chunk in legacy:
            if chunk.chunk_type == "parent":
                new_id = f"{ir.document_id}#{ns}s{seq}p"
                id_map[chunk.chunk_id] = new_id
            else:
                fallback_parent = f"{ir.document_id}#{ns}s{seq}p"
                new_id = (
                    f"{id_map.get(chunk.parent_id or '', fallback_parent)}"
                    f"c{chunk.chunk_id.rsplit('c', 1)[-1]}"
                )
            chunks.append(
                StructuredChunk(
                    chunk_id=new_id,
                    doc_id=chunk.doc_id,
                    chunk_type=chunk.chunk_type,
                    text=chunk.text,
                    page_no=_page_or_zero(chunk.page_no),
                    block_type="paragraph",
                    section_path=list(buffer_section),
                    parent_id=id_map.get(chunk.parent_id or "") if chunk.parent_id else None,
                    char_start=chunk.char_start,
                    char_end=chunk.char_end,
                    token_count=chunk.token_count,
                    block_ids=[b.block_id for b in buffer_blocks],
                )
            )
        text_buffer = []
        buffer_blocks = []
        heading_prefix = ""

    for block in blocks:
        page_no = _page_or_zero(block.page_no)

        if block.block_type == "title":
            flush_text()
            heading_prefix = block.text.strip()
            buffer_section = list(block.section_path) + [block.text.strip()]
            buffer_page = page_no
            # 标题本身也进库：保证"只搜标题"的场景能命中
            seq += 1
            title_text = block.text.strip()
            if title_text:
                chunks.append(
                    StructuredChunk(
                        chunk_id=f"{ir.document_id}#{ns}h{seq}",
                        doc_id=ir.document_id,
                        chunk_type="child",
                        text=title_text,
                        page_no=page_no,
                        block_type="title",
                        section_path=list(block.section_path),
                        char_start=0,
                        char_end=len(title_text),
                        token_count=count_tokens(title_text),
                        block_ids=[block.block_id],
                    )
                )
            continue

        if block.block_type == "table":
            flush_text()
            table = block.table
            if table is None:
                continue
            seq += 1
            chunks.extend(
                _table_chunks(
                    table,
                    doc_id=ir.document_id,
                    seq=seq,
                    page_no=page_no,
                    section_path=block.section_path,
                    block_id=block.block_id,
                    ns=ns,
                )
            )
            continue

        if block.block_type in {"image", "figure"}:
            flush_text()
            seq += 1
            chunks.extend(
                _image_chunks(
                    block,
                    doc_id=ir.document_id,
                    seq=seq,
                    page_no=page_no,
                    section_path=block.section_path,
                    ns=ns,
                )
            )
            continue

        # 正文 / 列表 / 页眉页脚等：进缓冲
        if block.block_type in {"header", "footer"}:
            continue  # 模板内容不进检索
        if not block.text.strip():
            continue
        if not text_buffer:
            buffer_page = page_no
            buffer_section = list(block.section_path)
        text_buffer.append(block.text.strip())
        buffer_blocks.append(block)
        if count_tokens("\n".join(text_buffer)) >= parent_size:
            flush_text()

    flush_text()
    return chunks
