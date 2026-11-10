"""增量更新 diff 单元测试。"""

from __future__ import annotations

from app.schemas.document import Chunk
from app.services.ingest.incremental import content_hash, plan_incremental


def make_chunk(chunk_id: str, text: str) -> Chunk:
    return Chunk(
        chunk_id=chunk_id,
        doc_id="doc1",
        chunk_type="child",
        text=text,
        page_no=1,
        char_start=0,
        char_end=len(text),
        token_count=len(text),
        parent_id="doc1#p1",
    )


def test_content_hash_ignores_whitespace() -> None:
    assert content_hash("检索  增强\n生成") == content_hash("检索 增强 生成")


def test_content_hash_changes_with_text() -> None:
    assert content_hash("方案A") != content_hash("方案B")


def test_no_change_writes_nothing() -> None:
    chunks = [make_chunk("c1", "内容一"), make_chunk("c2", "内容二")]
    existing = {content_hash(c.text): c.chunk_id for c in chunks}

    plan = plan_incremental(chunks, existing)
    assert plan.written == 0
    assert plan.deleted == 0


def test_changed_chunk_rewrites_only_that_chunk() -> None:
    original = [make_chunk("c1", "内容一"), make_chunk("c2", "内容二")]
    existing = {content_hash(c.text): c.chunk_id for c in original}

    updated = [make_chunk("c1", "内容一"), make_chunk("c2", "内容二（已修订）")]
    plan = plan_incremental(updated, existing)

    assert plan.written == 1
    assert plan.to_write[0].chunk_id == "c2"
    assert plan.deleted == 1


def test_removed_chunk_is_deleted() -> None:
    original = [make_chunk("c1", "内容一"), make_chunk("c2", "内容二")]
    existing = {content_hash(c.text): c.chunk_id for c in original}

    plan = plan_incremental([make_chunk("c1", "内容一")], existing)
    assert plan.written == 0
    assert plan.deleted == 1
    assert plan.to_delete_hashes == [content_hash("内容二")]


def test_added_chunk_is_written() -> None:
    existing = {content_hash("内容一"): "c1"}
    plan = plan_incremental(
        [make_chunk("c1", "内容一"), make_chunk("c2", "新增内容")],
        existing,
    )
    assert plan.written == 1
    assert plan.deleted == 0
    assert plan.to_write[0].chunk_id == "c2"


def test_empty_existing_writes_all() -> None:
    chunks = [make_chunk("c1", "内容一"), make_chunk("c2", "内容二")]
    plan = plan_incremental(chunks, {})
    assert plan.written == 2
    assert plan.deleted == 0
