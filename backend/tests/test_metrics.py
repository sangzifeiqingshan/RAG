"""评测指标计算单元测试。"""

from __future__ import annotations

from app.services.eval.metrics import (
    SampleResult,
    aggregate,
    citation_accuracy,
    context_recall,
    domain_refusal_rate,
    faithfulness,
    negative_refusal_rate,
    p95_latency,
)


def _in(qid: str, contexts: str = "", gold: list[str] | None = None, **overrides) -> SampleResult:
    base = {
        "qid": qid,
        "type": "in_domain",
        "expected": "answer",
        "gold_evidence": gold or [],
        "contexts_text": contexts,
        "refused": False,
    }
    base.update(overrides)
    return SampleResult(**base)


def _neg(qid: str, refused: bool) -> SampleResult:
    return SampleResult(qid=qid, type="hard_negative", expected="refuse", refused=refused)


def test_context_recall_hits_gold() -> None:
    results = [
        _in("a", contexts="年休假按工龄 5 至 20 天", gold=["年休假"]),
        _in("b", contexts="这是无关内容", gold=["年休假"]),
    ]
    assert context_recall(results) == 0.5


def test_context_recall_excludes_refused() -> None:
    results = [
        _in("a", contexts="年休假", gold=["年休假"]),
        _in("b", gold=["年休假"], refused=True),
    ]
    assert context_recall(results) == 1.0


def test_context_recall_empty_domain() -> None:
    assert context_recall([]) == 0.0


def test_citation_accuracy_counts_valid_citations() -> None:
    results = [
        _in("a", answer="答", citations=3, invalid_indices=0),
        _in("b", answer="答", citations=1, invalid_indices=1),
    ]
    assert citation_accuracy(results) == 0.5


def test_citation_accuracy_ignores_refused_and_empty() -> None:
    results = [
        _in("a", answer="答", citations=2, invalid_indices=0),
        _in("b", answer="", citations=0, invalid_indices=0),
        _in("c", answer="", citations=0, invalid_indices=0, refused=True),
    ]
    assert citation_accuracy(results) == 1.0


def test_negative_refusal_rate() -> None:
    results = [_neg("a", True), _neg("b", False), _neg("c", True)]
    assert negative_refusal_rate(results) == 2 / 3


def test_domain_refusal_rate_counts_misrejects() -> None:
    """域内误拒率只看 in_domain，负例的拒答不算「误拒」。"""
    results = [
        _in("a"),
        _in("b", refused=True),
        _neg("c", True),
        _neg("d", False),
    ]
    assert domain_refusal_rate(results) == 0.5


def test_refusal_rates_are_independent() -> None:
    """两个方向不能互相污染：负例全拒 + 域内全拒 时，两个值应各为 1.0 与 0.0。"""
    results = [_in("a", refused=True), _neg("b", True)]
    assert domain_refusal_rate(results) == 1.0
    assert negative_refusal_rate(results) == 1.0


def test_faithfulness_rule_based_coverage() -> None:
    results = [
        _in("a", answer="答", coverage=0.9),
        _in("b", answer="答", coverage=0.3),
    ]
    assert faithfulness(results) == 0.5


def test_p95_latency() -> None:
    results = [
        _in("a", elapsed_ms=100),
        _in("b", elapsed_ms=200),
        _in("c", elapsed_ms=300),
        _in("d", elapsed_ms=400),
        _in("e", elapsed_ms=500),
    ]
    # 与 scripts/eval_qa.py 的 percentile 口径一致：index = int(len * ratio)
    assert p95_latency(results) == 500.0


def test_aggregate_combines_all() -> None:
    results = [
        _in("a", contexts="年休假", gold=["年休假"], answer="答", citations=1, coverage=1.0),
        _neg("b", True),
    ]
    metrics = aggregate(results)
    assert metrics.total == 2
    assert metrics.answered == 1
    assert metrics.refused == 1
    assert metrics.context_recall == 1.0
    assert metrics.domain_refusal_rate == 0.0
    assert metrics.negative_refusal_rate == 1.0
