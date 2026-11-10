"""Cross-Encoder 重排：bge-reranker-v2-m3 对候选段落逐对打分。"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from app.core.model_paths import model_path
from app.core.settings import get_settings


@dataclass(slots=True)
class RerankHit:
    chunk_id: str
    score: float
    text: str
    doc_id: str
    parent_id: str
    page_no: int


class RerankerUnavailableError(RuntimeError):
    """重排模型不可用。"""


def _resolve_device(preferred: str) -> str:
    import torch

    if preferred.startswith("cuda") and not torch.cuda.is_available():
        return "cpu"
    return preferred


@lru_cache(maxsize=1)
def get_reranker():
    try:
        from FlagEmbedding import FlagReranker
    except ImportError as exc:  # pragma: no cover
        raise RerankerUnavailableError(f"FlagEmbedding 未安装：{exc}") from exc

    cfg = get_settings()
    device = _resolve_device(cfg.spec.embedding_model.dense.device)
    return FlagReranker(
        model_path(cfg.spec.reranker.model),
        use_fp16=device != "cpu",
        device=device,
    )


def rerank(query: str, candidates: list, top_n: int | None = None) -> list[RerankHit]:
    """candidates: 具备 chunk_id/text/doc_id/parent_id/page_no 属性的对象列表。"""
    if not candidates:
        return []

    cfg = get_settings()
    model = get_reranker()
    limit = top_n or cfg.spec.reranker.top_n

    pairs = [[query, candidate.text] for candidate in candidates]
    scores = model.compute_score(pairs, normalize=True)
    if isinstance(scores, float):
        scores = [scores]

    ranked = sorted(zip(candidates, scores, strict=True), key=lambda item: item[1], reverse=True)
    return [
        RerankHit(
            chunk_id=candidate.chunk_id,
            score=float(score),
            text=candidate.text,
            doc_id=candidate.doc_id,
            parent_id=candidate.parent_id,
            page_no=candidate.page_no,
        )
        for candidate, score in ranked[:limit]
    ]
