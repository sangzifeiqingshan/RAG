"""bge-m3 向量化封装：单模型同时产出稠密与稀疏向量。"""

from __future__ import annotations

from functools import lru_cache

from app.core.model_paths import model_path
from app.core.settings import get_settings


class EmbedderUnavailableError(RuntimeError):
    """向量化模型不可用。"""


def _resolve_device(preferred: str) -> str:
    import torch

    if preferred.startswith("cuda") and not torch.cuda.is_available():
        return "cpu"
    return preferred


@lru_cache(maxsize=1)
def get_embedder():
    """懒加载 bge-m3，首次调用会占用显存。"""
    try:
        from FlagEmbedding import BGEM3FlagModel
    except ImportError as exc:  # pragma: no cover
        raise EmbedderUnavailableError(f"FlagEmbedding 未安装：{exc}") from exc

    cfg = get_settings()
    spec = cfg.spec
    device = _resolve_device(spec.embedding_model.dense.device)
    return BGEM3FlagModel(
        model_path(spec.embedding_model.dense.name),
        use_fp16=device != "cpu",
        device=device,
    )


def embed_texts(texts: list[str], batch_size: int | None = None) -> list[dict]:
    """返回 [{dense: list[float], sparse: dict[int, float]}, ...]。"""
    if not texts:
        return []

    spec = get_settings().spec
    model = get_embedder()
    output = model.encode(
        texts,
        batch_size=batch_size or spec.embedding_model.dense.batch_size,
        max_length=1024,
        return_dense=True,
        return_sparse=spec.embedding_model.sparse.enabled,
        return_colbert_vecs=False,
    )

    dense_vectors = output["dense_vecs"]
    lexical = output.get("lexical_weights") or [{} for _ in texts]

    results: list[dict] = []
    for index, vector in enumerate(dense_vectors):
        sparse = {int(token_id): float(weight) for token_id, weight in lexical[index].items()}
        results.append({"dense": vector.tolist(), "sparse": sparse})
    return results


def embed_query(text: str) -> dict:
    return embed_texts([text])[0]
