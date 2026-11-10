"""上下文压缩单元测试。"""

from __future__ import annotations

from app.services.generate.compress import (
    MIN_KEEP,
    _truncate_by_score,
    compress_contexts,
    total_tokens,
)
from app.services.ingest.splitter import count_tokens
from app.services.retrieve.pipeline import Context


def _ctx(text: str, score: float, pid: str) -> Context:
    return Context(
        parent_id=pid,
        doc_id="d1",
        page_no=1,
        text=text,
        score=score,
        char_start=0,
        char_end=len(text),
    )


def _long(text_token_target: int) -> str:
    """构造约 text_token_target 个 token 的文本。"""
    sentence = "这是用于测试上下文压缩的填充文本内容。"  # 约 10 token
    repeats = (text_token_target // count_tokens(sentence)) + 1
    return sentence * repeats


def test_total_tokens_sums_contexts() -> None:
    a = _ctx("你好世界", 0.9, "p1")
    b = _ctx("检索增强生成", 0.8, "p2")
    assert total_tokens([a, b]) == count_tokens("你好世界") + count_tokens("检索增强生成")


def test_truncate_drops_lowest_score() -> None:
    contexts = [
        _ctx(_long(500), 0.9, "p1"),
        _ctx(_long(500), 0.8, "p2"),
        _ctx(_long(500), 0.3, "p3"),
    ]
    kept = _truncate_by_score(contexts, budget=count_tokens(_long(500)) * 2 + 10)
    ids = [item.parent_id for item in kept]
    assert "p3" not in ids
    assert "p1" in ids and "p2" in ids


def test_truncate_keeps_at_least_min() -> None:
    contexts = [
        _ctx(_long(500), 0.9, "p1"),
        _ctx(_long(500), 0.8, "p2"),
    ]
    # 预算极小，但最少保留 MIN_KEEP 条
    kept = _truncate_by_score(contexts, budget=1)
    assert len(kept) == MIN_KEEP


def test_truncate_preserves_original_order() -> None:
    contexts = [
        _ctx(_long(500), 0.3, "p1"),
        _ctx(_long(500), 0.9, "p2"),
        _ctx(_long(500), 0.8, "p3"),
    ]
    kept = _truncate_by_score(contexts, budget=count_tokens(_long(500)) * 2 + 10)
    # 保留高分 p2、p3，但顺序仍按原始 p1/p2/p3 中幸存者的先后
    assert [item.parent_id for item in kept] == ["p2", "p3"]


def test_compress_noop_when_within_budget() -> None:
    contexts = [_ctx("短文本", 0.9, "p1"), _ctx("另一个短文本", 0.8, "p2")]
    result = compress_contexts(contexts, budget=10_000)
    assert result == contexts


def test_compress_truncates_when_over_budget() -> None:
    contexts = [
        _ctx(_long(500), 0.9, "p1"),
        _ctx(_long(500), 0.8, "p2"),
        _ctx(_long(500), 0.2, "p3"),
    ]
    budget = count_tokens(_long(500)) * 2 + 10
    result = compress_contexts(contexts, budget=budget)
    assert total_tokens(result) <= budget
    assert [item.parent_id for item in result] == ["p1", "p2"]


def test_compress_empty_returns_empty() -> None:
    assert compress_contexts([], budget=100) == []
