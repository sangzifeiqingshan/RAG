"""RAG 3.0 P0：检索指标补齐（Precision@K / NDCG@K / HitRate / Recall@1/3）。

约定：
- 相关性判定复用 `is_hit` 的词元匹配口径（expected 支持 str | list[str]）；
- 命中即相关（二值相关），NDCG 按二值理想 DCG 归一；
- 所有函数对"未命中"返回 0，对"无期望内容"返回 None（调用方显示 NO_DATA）。
"""

from __future__ import annotations

import math

from app.services.ingest.evaluation.rag_metrics import is_hit


def recall_at(retrieved_texts: list[str], expected: str | list[str], k: int) -> int:
    """0/1：前 K 条里是否命中期望内容。"""
    return int(is_hit(retrieved_texts[:k], expected))


def precision_at(retrieved_texts: list[str], expected: str | list[str], k: int) -> float:
    """Precision@K：前 K 条中"包含期望内容"的条目占比。

    语义：期望内容通常只对应 1 个证据块，二值精确率衡量"有多少噪音混进 top-K"。
    K 超过返回条数时按实际条数计算（空列表返回 0.0）。
    """
    window = retrieved_texts[:k]
    if not window:
        return 0.0
    hits = sum(1 for text in window if is_hit([text], expected))
    return hits / len(window)


def hit_rate(retrieved_texts: list[str], expected: str | list[str]) -> int:
    """HitRate：全部召回结果中是否命中（等价于无截断的 recall）。"""
    return int(is_hit(retrieved_texts, expected))


def ndcg_at(retrieved_texts: list[str], expected: str | list[str], k: int) -> float:
    """NDCG@K：二值相关下的 NDCG。

    DCG = sum(rel_i / log2(i+1))，rel∈{0,1}；
    IDCG = 1（期望内容只有一条，理想排名是第 1 位）。
    因此 NDCG@K = 1/log2(rank+1)，未命中为 0。
    """
    for rank, text in enumerate(retrieved_texts[:k], start=1):
        if is_hit([text], expected):
            return 1.0 / math.log2(rank + 1)
    return 0.0


def mrr_at(retrieved_texts: list[str], expected: str | list[str], k: int = 10) -> float:
    """MRR@K：与 rag_metrics.mrr 相同口径，这里提供统一入口。"""
    from app.services.ingest.evaluation.rag_metrics import mrr

    return mrr(retrieved_texts, expected, k)


def summarize_retrieval(rows: list[dict]) -> dict:
    """聚合逐问题检索指标；None/缺失记 NO_DATA。"""
    summary: dict[str, float | str] = {}
    for key in (
        "recall_at_1",
        "recall_at_3",
        "recall_at_5",
        "recall_at_10",
        "precision_at_5",
        "ndcg_at_5",
        "mrr",
        "hit_rate",
        "retrieval_ms",
    ):
        values = [row[key] for row in rows if isinstance(row.get(key), (int, float))]
        summary[key] = round(sum(values) / len(values), 4) if values else "NO_DATA"
    summary["questions"] = len(rows)
    # 可回答性问题单独统计：answerable 问题的召回，与拒答判定的正确率
    answerable = [row for row in rows if row.get("answerable")]
    if answerable:
        summary["answerable_hit_rate"] = round(
            sum(int(row.get("hit_rate") or 0) for row in answerable) / len(answerable), 4
        )
    refusals = [row for row in rows if not row.get("answerable")]
    if refusals:
        correct_refusals = sum(
            1 for row in refusals if row.get("refused") and not row.get("answer")
        )
        summary["correct_refusal_rate"] = round(correct_refusals / len(refusals), 4)
    return summary
