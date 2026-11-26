"""RAG 3.0 P0 测试：新检索指标 + LLM 裁判（替身）。"""

from __future__ import annotations

import pytest
from app.services.ingest.evaluation.judge import judge_answer, judge_faithfulness
from app.services.ingest.evaluation.qa_metrics import (
    hit_rate,
    mrr_at,
    ndcg_at,
    precision_at,
    recall_at,
    summarize_retrieval,
)

TEXTS = [
    "East region revenue grew to 100.",
    "West region revenue was 90.",
    "Unrelated note about office chairs.",
    "East region Q2 forecast is 120.",
]


def test_recall_at_various_k() -> None:
    expected = ["East", "100"]
    assert recall_at(TEXTS, expected, 1) == 1
    assert recall_at(TEXTS, expected, 3) == 1
    assert recall_at(["无关", "内容"], expected, 5) == 0


def test_precision_at_counts_noise() -> None:
    expected = ["East", "100"]
    # top1 命中，top2/top3 不含 → precision 1/3
    assert precision_at(TEXTS, expected, 3) == pytest.approx(1 / 3, abs=1e-4)
    assert precision_at(TEXTS, expected, 1) == 1.0
    assert precision_at([], expected, 5) == 0.0


def test_ndcg_at_binary() -> None:
    import math

    expected = ["East", "100"]
    # 命中排第 1 → 1.0
    assert ndcg_at(TEXTS, expected, 5) == pytest.approx(1.0, abs=1e-4)
    assert ndcg_at(["无关"], expected, 5) == 0.0

    # 单词元期望且排在第 2 位 → 1/log2(3)
    assert ndcg_at(["West region was 90.", "East region grew."], "East", 5) == pytest.approx(1 / math.log2(3), abs=1e-4)


def test_hit_rate_and_mrr_at() -> None:
    expected = ["West", "90"]
    assert hit_rate(TEXTS, expected) == 1
    assert mrr_at(TEXTS, expected, 10) == pytest.approx(0.5, abs=1e-4)


def test_summarize_retrieval_separates_answerable() -> None:
    rows = [
        {"answerable": True, "hit_rate": 1, "recall_at_5": 1, "retrieval_ms": 100},
        {"answerable": True, "hit_rate": 0, "recall_at_5": 0, "retrieval_ms": 200},
        {"answerable": False, "refused": True, "answer": "", "hit_rate": None},
        {"answerable": False, "refused": False, "answer": "瞎答", "hit_rate": None},
    ]
    summary = summarize_retrieval(rows)
    assert summary["answerable_hit_rate"] == pytest.approx(0.5, abs=1e-4)
    assert summary["correct_refusal_rate"] == pytest.approx(0.5, abs=1e-4)
    assert summary["retrieval_ms"] == pytest.approx(150, abs=1e-4)


# ---------- LLM 裁判（注入替身） ----------


def fake_llm_factory(raw: str):
    return lambda prompt: raw


def test_judge_answer_parses_score() -> None:
    raw = '{"score": 0.9, "reason": "数值一致"}'
    result = judge_answer("Q", "标准", "回答", llm=fake_llm_factory(raw))
    assert result is not None
    assert result["score"] == pytest.approx(0.9, abs=1e-4)


def test_judge_answer_invalid_output_returns_none() -> None:
    assert judge_answer("Q", "标准", "回答", llm=fake_llm_factory("我不是 JSON")) is None
    assert judge_answer("Q", "标准", "回答", llm=fake_llm_factory('{"score": 5}')) is None


def test_judge_answer_llm_error_returns_none() -> None:
    def broken(prompt):
        raise RuntimeError("429")

    assert judge_answer("Q", "标准", "回答", llm=broken) is None


def test_judge_faithfulness_requires_evidence() -> None:
    raw = '{"score": 1.0, "reason": "全部有据"}'
    assert judge_faithfulness("回答", ["证据1", "证据2"], llm=fake_llm_factory(raw))["score"] == 1.0
    assert judge_faithfulness("回答", [], llm=fake_llm_factory(raw)) is None
    assert judge_faithfulness("", ["证据"], llm=fake_llm_factory(raw)) is None
