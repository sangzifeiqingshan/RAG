"""孤儿向量判定单元测试。"""

from __future__ import annotations

from app.services.ingest.orphans import classify_orphans


def test_normal_rows_are_not_orphans() -> None:
    rows = [
        {"chunk_id": "c1", "kb_id": "kb_a", "doc_id": "d1"},
        {"chunk_id": "c2", "kb_id": "kb_b", "doc_id": "d2"},
    ]
    orphans = classify_orphans(rows, {"kb_a", "kb_b"}, {"d1", "d2"})
    assert orphans == {}


def test_unknown_kb_id_is_orphan() -> None:
    rows = [{"chunk_id": "c1", "kb_id": "kb_ghost", "doc_id": "d1"}]
    orphans = classify_orphans(rows, {"kb_a"}, {"d1"})
    assert orphans == {"kb_ghost": ["c1"]}


def test_unknown_doc_id_is_orphan() -> None:
    rows = [{"chunk_id": "c1", "kb_id": "kb_a", "doc_id": "d_ghost"}]
    orphans = classify_orphans(rows, {"kb_a"}, {"d1"})
    assert orphans == {"kb_a": ["c1"]}


def test_missing_both_is_orphan() -> None:
    rows = [{"chunk_id": "c1", "kb_id": "kb_ghost", "doc_id": "d_ghost"}]
    orphans = classify_orphans(rows, {"kb_a"}, {"d1"})
    assert orphans == {"kb_ghost": ["c1"]}


def test_empty_kb_id_grouped_as_placeholder() -> None:
    rows = [{"chunk_id": "c1", "kb_id": "", "doc_id": "d1"}]
    orphans = classify_orphans(rows, {"kb_a"}, {"d1"})
    assert orphans == {"(空)": ["c1"]}


def test_mixed_rows_grouped_by_kb() -> None:
    rows = [
        {"chunk_id": "c1", "kb_id": "kb_a", "doc_id": "d1"},
        {"chunk_id": "c2", "kb_id": "kb_ghost", "doc_id": "d1"},
        {"chunk_id": "c3", "kb_id": "kb_ghost", "doc_id": "d2"},
        {"chunk_id": "c4", "kb_id": "kb_b", "doc_id": "d_ghost"},
    ]
    orphans = classify_orphans(rows, {"kb_a", "kb_b"}, {"d1", "d2"})
    assert orphans == {"kb_ghost": ["c2", "c3"], "kb_b": ["c4"]}


def test_empty_input_returns_empty() -> None:
    assert classify_orphans([], {"kb_a"}, {"d1"}) == {}
