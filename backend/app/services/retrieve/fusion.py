"""RRF 融合：把多路召回结果按排名倒数加权合并，无需分数归一化。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True)
class FusedHit:
    chunk_id: str
    score: float
    sources: dict[str, int]


def rrf_fuse(
    ranked_lists: dict[str, list[str]],
    weights: dict[str, float] | None = None,
    k: int = 60,
) -> list[FusedHit]:
    """按 RRF 公式 sum(weight / (k + rank)) 合并多路结果。

    ranked_lists: {路名: [chunk_id, ...]}，顺序即排名
    weights:      {路名: 权重}，缺省为 1.0
    """
    if k < 1:
        raise ValueError("rrf k 必须大于等于 1")

    scores: dict[str, float] = {}
    sources: dict[str, dict[str, int]] = {}

    for name, chunk_ids in ranked_lists.items():
        weight = (weights or {}).get(name, 1.0)
        if weight <= 0:
            continue
        for rank, chunk_id in enumerate(chunk_ids, start=1):
            scores[chunk_id] = scores.get(chunk_id, 0.0) + weight / (k + rank)
            sources.setdefault(chunk_id, {})[name] = rank

    fused = [
        FusedHit(chunk_id=chunk_id, score=score, sources=sources[chunk_id])
        for chunk_id, score in scores.items()
    ]
    fused.sort(key=lambda hit: hit.score, reverse=True)
    return fused


def coverage(fused: list[FusedHit], hit_count: int) -> float:
    """多路一致率：命中路数达到 hit_count 的候选占比。"""
    if not fused:
        return 0.0
    matched = sum(1 for hit in fused if len(hit.sources) >= hit_count)
    return matched / len(fused)
