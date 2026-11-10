"""父子分块单元测试。"""

from __future__ import annotations

import pytest
from app.schemas.document import ParsedBlock
from app.services.ingest.splitter import count_tokens, split_parent_child


def make_blocks(count: int, chars_per_block: int = 200) -> list[ParsedBlock]:
    return [
        ParsedBlock(
            text=f"块{index}：" + "检索增强生成" * (chars_per_block // 6), page_no=index + 1
        )
        for index in range(count)
    ]


def test_short_text_single_parent_and_child() -> None:
    blocks = [ParsedBlock(text="很短的一段内容", page_no=1)]
    chunks = split_parent_child(blocks, "doc1", child_size=300, child_overlap=60, parent_size=1200)

    parents = [c for c in chunks if c.chunk_type == "parent"]
    children = [c for c in chunks if c.chunk_type == "child"]
    assert len(parents) == 1
    assert len(children) == 1
    assert children[0].parent_id == parents[0].chunk_id


def test_child_offsets_align_with_parent_text() -> None:
    blocks = make_blocks(4)
    chunks = split_parent_child(blocks, "doc2", child_size=100, child_overlap=20, parent_size=400)
    parents = {c.chunk_id: c for c in chunks if c.chunk_type == "parent"}

    children = [c for c in chunks if c.chunk_type == "child"]
    assert children
    for child in children:
        parent = parents[child.parent_id]
        assert parent.text[child.char_start : child.char_end] == child.text


def test_child_token_size_respected() -> None:
    blocks = make_blocks(3)
    chunks = split_parent_child(blocks, "doc3", child_size=120, child_overlap=24, parent_size=480)
    for child in (c for c in chunks if c.chunk_type == "child"):
        assert child.token_count <= 120


def test_consecutive_children_overlap() -> None:
    text = "检索增强生成系统由召回、重排与生成三个阶段组成。" * 30
    blocks = [ParsedBlock(text=text, page_no=1)]
    chunks = split_parent_child(blocks, "doc4", child_size=120, child_overlap=30, parent_size=480)
    children = [c for c in chunks if c.chunk_type == "child"]
    assert len(children) >= 3

    first, second = children[0], children[1]
    assert second.char_start < first.char_end
    assert second.char_start > first.char_start


def test_overlap_smaller_than_one_sentence_degrades_to_no_overlap() -> None:
    """重叠预算不足一个完整句子时，按句对齐切分不产生重叠。"""
    text = "检索增强生成系统由召回、重排与生成三个阶段组成。" * 30
    blocks = [ParsedBlock(text=text, page_no=1)]
    chunks = split_parent_child(blocks, "doc4b", child_size=60, child_overlap=5, parent_size=480)
    by_parent: dict[str, list] = {}
    for chunk in (c for c in chunks if c.chunk_type == "child"):
        by_parent.setdefault(chunk.parent_id, []).append(chunk)

    for siblings in by_parent.values():
        for previous, current in zip(siblings, siblings[1:], strict=False):
            assert current.char_start == previous.char_end


def test_parent_size_grouping() -> None:
    blocks = make_blocks(6, chars_per_block=240)
    chunks = split_parent_child(blocks, "doc5", child_size=150, child_overlap=30, parent_size=500)
    parents = [c for c in chunks if c.chunk_type == "parent"]
    assert len(parents) >= 2
    for parent in parents:
        assert parent.token_count <= 500


def test_chunk_ids_are_unique() -> None:
    chunks = split_parent_child(make_blocks(5), "doc6")
    ids = [c.chunk_id for c in chunks]
    assert len(ids) == len(set(ids))


def test_page_number_propagated_from_first_block() -> None:
    blocks = [
        ParsedBlock(text="第一页内容" * 20, page_no=1),
        ParsedBlock(text="第二页内容" * 20, page_no=2),
    ]
    chunks = split_parent_child(blocks, "doc7", child_size=200, child_overlap=40, parent_size=400)
    parents = [c for c in chunks if c.chunk_type == "parent"]
    assert parents[0].page_no == 1


def test_invalid_overlap_raises() -> None:
    with pytest.raises(ValueError, match="child_overlap"):
        split_parent_child(make_blocks(1), "doc8", child_size=100, child_overlap=100)


def test_invalid_parent_size_raises() -> None:
    with pytest.raises(ValueError, match="parent_size"):
        split_parent_child(make_blocks(1), "doc9", child_size=300, parent_size=400)


def test_empty_blocks_returns_empty() -> None:
    assert split_parent_child([], "doc10") == []


def test_count_tokens_positive() -> None:
    assert count_tokens("检索增强生成") > 0
    assert count_tokens("") == 0
