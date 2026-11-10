"""标准问答对（FAQ）精确匹配。

命中后直接返回人工审核过的标准答案，不经过 LLM。匹配用 bge-m3 语义
相似度：把 query 与所有启用 FAQ 的问题批量编码后做余弦相似度，超过阈值
即命中。FAQ 量级通常较小（几十到几百条），批量编码开销可忽略。

匹配失败（模型不可用、DB 异常等）一律降级为「不命中」，走常规 RAG 链路，
绝不阻断主流程。
"""

from __future__ import annotations

from dataclasses import dataclass

from app.core.settings import get_settings
from app.services.ingest.embedder import embed_texts


@dataclass(slots=True)
class FaqHit:
    faq_id: int
    question: str
    answer: str
    score: float


def cosine(left: list[float], right: list[float]) -> float:
    """bge-m3 输出已 L2 归一化，点积即余弦相似度。"""
    return sum(a * b for a, b in zip(left, right, strict=True))


def _load_candidates(db, kb_ids: list[str], limit: int) -> list[FaqHit]:
    from sqlalchemy import select

    from app.models.faq import FaqPair

    rows = db.scalars(
        select(FaqPair)
        .where(FaqPair.kb_id.in_(kb_ids), FaqPair.enabled.is_(True))
        .order_by(FaqPair.id)
        .limit(limit)
    ).all()
    return [FaqHit(faq_id=r.id, question=r.question, answer=r.answer, score=0.0) for r in rows]


def match_faq(db, query: str, kb_ids: list[str]) -> FaqHit | None:
    """在指定知识库内做语义匹配，返回最高分命中项；无命中返回 None。"""
    cfg = get_settings()
    faq_cfg = cfg.spec.faq
    if not faq_cfg.enabled:
        return None

    text = query.strip()
    if not text or not kb_ids:
        return None

    try:
        candidates = _load_candidates(db, kb_ids, faq_cfg.max_candidates)
        if not candidates:
            return None

        vectors = embed_texts([text] + [c.question for c in candidates])
        query_vector = vectors[0]["dense"]

        best: FaqHit | None = None
        for candidate, vec in zip(candidates, vectors[1:], strict=True):
            score = cosine(query_vector, vec["dense"])
            if best is None or score > best.score:
                candidate.score = score
                best = candidate

        if best is not None and best.score >= faq_cfg.similarity_threshold:
            return best
        return None
    except Exception:  # noqa: BLE001 - 匹配失败降级走 RAG
        return None
