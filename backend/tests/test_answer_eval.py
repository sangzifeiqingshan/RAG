"""P2 测试：可回答性分类 / 证据质量 / 引用一致性（judge 替身）。"""

from __future__ import annotations

import pytest
from app.services.ingest.evaluation.answer_eval import (
    citation_support,
    classify_answerability,
    evidence_quality,
)
from app.services.retrieve.pipeline import Context, RetrievalResult


def make_result(contexts, rerank_top1=0.5, refused=False):
    return RetrievalResult(
        contexts=contexts,
        rerank_top1=rerank_top1,
        refused=refused,
        answerability=classify_answerability(
            RetrievalResult(contexts=contexts, rerank_top1=rerank_top1, refused=refused)
        ),
    )


def ctx(text: str, score: float = 0.5) -> Context:
    return Context(parent_id="p", doc_id="d", page_no=1, text=text, score=score,
                   char_start=0, char_end=len(text))


# ---------- 可回答性分类 ----------


def test_no_evidence_when_refused_or_empty() -> None:
    assert classify_answerability(RetrievalResult(contexts=[], refused=True)) == "no_evidence"
    assert classify_answerability(RetrievalResult(contexts=[])) == "no_evidence"


def test_weak_evidence_when_sparse_or_low_score() -> None:
    weak = make_result([ctx("只此一条", 0.3)], rerank_top1=0.3)
    assert weak.answerability == "weak_evidence"

    low_score = make_result([ctx("a", 0.05), ctx("b", 0.05)], rerank_top1=0.05)
    assert low_score.answerability == "weak_evidence"


def test_ok_when_evidence_sufficient() -> None:
    ok = make_result([ctx("第一条", 0.4), ctx("第二条", 0.3), ctx("第三条", 0.2)], rerank_top1=0.4)
    assert ok.answerability == "ok"


# ---------- 证据质量评分 ----------


def test_evidence_quality_scores() -> None:
    result = RetrievalResult(contexts=[ctx("aaa", 0.6), ctx("aaa", 0.4), ctx("bbb", 0.2)])
    quality = evidence_quality(result)

    assert quality["count"] == 3
    assert quality["relevance"] == pytest.approx(0.4, abs=1e-4)
    assert quality["max_relevance"] == pytest.approx(0.6, abs=1e-4)
    assert quality["diversity"] == pytest.approx(2 / 3, abs=1e-4)  # aaa 重复


def test_evidence_quality_empty() -> None:
    quality = evidence_quality(RetrievalResult(contexts=[]))
    assert quality["count"] == 0
    assert quality["relevance"] is None


# ---------- 引用一致性 ----------

ANSWER = "主管的报销上限是150元[[1]]。普通员工需要部门审批[[2]]。"
CONTEXTS = [ctx("主管报销上限为150元", 0.5), ctx("普通员工每次80元需要部门审批", 0.4)]


def test_citation_support_all_supported() -> None:
    raw = '{"supported": true, "reason": "证据包含该数值"}'
    result = citation_support(ANSWER, CONTEXTS, llm=lambda prompt: raw)

    assert result is not None
    assert result["checked"] == 2
    assert result["support_rate"] == 1.0
    assert result["unsupported"] == []


def test_citation_support_detects_unsupported() -> None:
    responses = iter([
        '{"supported": false, "reason": "证据没有150元"}',
        '{"supported": true, "reason": "审批流程一致"}',
    ])
    result = citation_support(ANSWER, CONTEXTS, llm=lambda prompt: next(responses))

    assert result["support_rate"] == pytest.approx(0.5, abs=1e-4)
    assert result["unsupported"][0]["index"] == 1


def test_citation_support_missing_index_recorded() -> None:
    # 回答里引用了 [[3]]，但上下文只有 1/2 号引用
    result = citation_support("事实A[[3]]。", CONTEXTS, llm=lambda prompt: '{"supported": true}')
    assert result is not None
    assert result["unsupported"][0]["reason"] == "引用编号不存在"


def test_citation_support_no_citations_returns_none() -> None:
    assert citation_support("没有引用的回答。", CONTEXTS, llm=lambda prompt: "{}") is None
    assert citation_support("", CONTEXTS, llm=lambda prompt: "{}") is None


def test_citation_support_llm_error_skips_gracefully() -> None:
    def broken(prompt):
        raise RuntimeError("429")

    result = citation_support(ANSWER, CONTEXTS, llm=broken)
    # 两条都调用失败 → checked 0 → None（NO_DATA，不编造）
    assert result is None
