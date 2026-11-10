"""父子分块：child 建索引保精度，parent 送 LLM 保上下文完整性。

切分按「句子级原子单元」打包，保证 chunk 与原文严格对齐
（parent.text[start:end] == child.text），避免按 token 硬切切断多字节字符。
"""

from __future__ import annotations

from functools import lru_cache

import tiktoken

from app.schemas.document import Chunk, ParsedBlock

_SENTENCE_ENDINGS = "。！？；!?;\n"


@lru_cache(maxsize=1)
def _encoder() -> tiktoken.Encoding:
    return tiktoken.get_encoding("cl100k_base")


def count_tokens(text: str) -> int:
    if not text:
        return 0
    return len(_encoder().encode(text))


def _atomic_units(text: str) -> list[tuple[int, int]]:
    """按句末标点切出原子单元，返回字符区间列表。"""
    units: list[tuple[int, int]] = []
    start = 0
    for index, char in enumerate(text):
        if char in _SENTENCE_ENDINGS:
            end = index + 1
            if end > start:
                units.append((start, end))
            start = end
    if start < len(text):
        units.append((start, len(text)))
    return units


def _hard_split(text: str, start: int, end: int, size: int) -> list[tuple[int, int]]:
    """单句超长时按字符二分切成不超过 size token 的片段。"""
    pieces: list[tuple[int, int]] = []
    cursor = start
    while cursor < end:
        low, high = cursor + 1, end
        best = cursor + 1
        while low <= high:
            mid = (low + high) // 2
            if count_tokens(text[cursor:mid]) <= size:
                best = mid
                low = mid + 1
            else:
                high = mid - 1
        pieces.append((cursor, best))
        cursor = best
    return pieces


def _normalize_units(text: str, size: int) -> list[tuple[int, int]]:
    units: list[tuple[int, int]] = []
    for start, end in _atomic_units(text):
        if count_tokens(text[start:end]) <= size:
            units.append((start, end))
        else:
            units.extend(_hard_split(text, start, end, size))
    return units


def _pack_spans(
    text: str, units: list[tuple[int, int]], size: int, overlap: int
) -> list[tuple[int, int]]:
    """贪心打包原子单元，形成不超过 size token 的窗口，相邻窗口带 overlap。"""
    spans: list[tuple[int, int]] = []
    total = len(units)
    index = 0

    while index < total:
        start = units[index][0]
        cursor = index
        while cursor < total:
            end = units[cursor][1]
            if count_tokens(text[start:end]) > size and cursor > index:
                break
            cursor += 1
        end = units[cursor - 1][1]
        spans.append((start, end))

        if cursor >= total:
            break

        # 回退若干单元形成重叠
        rewind = cursor
        while rewind > index and count_tokens(text[units[rewind - 1][0] : end]) <= overlap:
            rewind -= 1
        index = rewind if rewind > index else cursor

    return spans


def _group_parents(blocks: list[ParsedBlock], parent_size: int) -> list[tuple[str, int]]:
    """把 block 聚合成 parent 文本，返回 (父文本, 起始页)。"""
    parents: list[tuple[str, int]] = []
    buffer: list[str] = []
    tokens = 0
    start_page = 1

    def flush() -> None:
        nonlocal buffer, tokens
        if buffer:
            parents.append(("\n\n".join(buffer), start_page))
        buffer = []
        tokens = 0

    for block in blocks:
        text = block.text
        if not text:
            continue
        block_tokens = count_tokens(text)

        if block_tokens > parent_size:
            flush()
            for span_start, span_end in _pack_spans(
                text, _normalize_units(text, parent_size), parent_size, 0
            ):
                parents.append((text[span_start:span_end], block.page_no))
            start_page = block.page_no
            continue

        if not buffer:
            start_page = block.page_no

        if tokens + block_tokens > parent_size:
            flush()
            start_page = block.page_no

        buffer.append(text)
        tokens += block_tokens

    flush()
    return parents


def split_parent_child(
    blocks: list[ParsedBlock],
    doc_id: str,
    child_size: int = 300,
    child_overlap: int = 60,
    parent_size: int = 1200,
    min_chunk_chars: int = 80,
) -> list[Chunk]:
    """生成 parent 与 child 两类 chunk，child 通过 parent_id 指回父块。"""
    if child_overlap >= child_size:
        raise ValueError("child_overlap 必须小于 child_size")
    if parent_size < child_size * 2:
        raise ValueError("parent_size 必须不小于 child_size 的两倍")

    chunks: list[Chunk] = []
    for parent_index, (parent_text, page_no) in enumerate(
        _group_parents(blocks, parent_size), start=1
    ):
        parent_id = f"{doc_id}#p{parent_index}"
        chunks.append(
            Chunk(
                chunk_id=parent_id,
                doc_id=doc_id,
                chunk_type="parent",
                text=parent_text,
                page_no=page_no,
                char_start=0,
                char_end=len(parent_text),
                token_count=count_tokens(parent_text),
            )
        )

        units = _normalize_units(parent_text, child_size)
        spans = _pack_spans(parent_text, units, child_size, child_overlap)

        # 仅合并过短的尾块，避免产生碎片
        if len(spans) > 1:
            tail_start, tail_end = spans[-1]
            if tail_end - tail_start < min_chunk_chars:
                prev_start, _ = spans[-2]
                spans[-2:] = [(prev_start, tail_end)]

        for child_index, (start, end) in enumerate(spans, start=1):
            piece = parent_text[start:end]
            chunks.append(
                Chunk(
                    chunk_id=f"{parent_id}c{child_index}",
                    doc_id=doc_id,
                    chunk_type="child",
                    text=piece,
                    page_no=page_no,
                    char_start=start,
                    char_end=end,
                    token_count=count_tokens(piece),
                    parent_id=parent_id,
                )
            )
    return chunks
