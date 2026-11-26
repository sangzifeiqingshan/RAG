"""布局级指标：bbox IoU 与块匹配。

说明：只在"双方都有 bbox"的块上计算，缺失 bbox 不参与（不能拿 0 当惩罚，
否则没坐标的格式会显得很差）。
"""

from __future__ import annotations

from dataclasses import dataclass

Box = tuple[float, float, float, float]


def iou(a: Box, b: Box) -> float:
    """两个框的交并比；面积非法时返回 0。"""
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    if ax1 <= ax0 or ay1 <= ay0 or bx1 <= bx0 or by1 <= by0:
        return 0.0
    inter_w = max(0.0, min(ax1, bx1) - max(ax0, bx0))
    inter_h = max(0.0, min(ay1, by1) - max(ay0, by0))
    inter = inter_w * inter_h
    if inter <= 0:
        return 0.0
    union = (ax1 - ax0) * (ay1 - ay0) + (bx1 - bx0) * (by1 - by0) - inter
    return inter / union if union > 0 else 0.0


@dataclass(slots=True)
class MatchResult:
    matched: int
    mean_iou: float
    unmatched_pred: int
    unmatched_gold: int


def match_boxes(
    pred: list[tuple[str, Box]], gold: list[tuple[str, Box]], *, threshold: float = 0.5
) -> MatchResult:
    """贪心匹配：按 IoU 从高到低配对，同类型优先。

    pred / gold 的元素是 (block_type, bbox)。
    """
    candidates: list[tuple[float, int, int]] = []
    for pi, (ptype, pbox) in enumerate(pred):
        for gi, (gtype, gbox) in enumerate(gold):
            score = iou(pbox, gbox)
            if score >= threshold and ptype == gtype:
                candidates.append((score, pi, gi))

    candidates.sort(reverse=True)
    used_pred: set[int] = set()
    used_gold: set[int] = set()
    scores: list[float] = []
    for score, pi, gi in candidates:
        if pi in used_pred or gi in used_gold:
            continue
        used_pred.add(pi)
        used_gold.add(gi)
        scores.append(score)

    return MatchResult(
        matched=len(scores),
        mean_iou=sum(scores) / len(scores) if scores else 0.0,
        unmatched_pred=len(pred) - len(used_pred),
        unmatched_gold=len(gold) - len(used_gold),
    )
