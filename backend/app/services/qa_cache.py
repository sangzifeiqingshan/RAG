"""Redis 语义缓存：相似问题直接复用历史回答，省掉一次 LLM 调用。

与 FAQ 不同，缓存是「运行时自动积累」的：每次正常 RAG 回答后，把
(query, answer) 写入缓存；下次遇到语义相近的问题（余弦相似度超过
`faq.cache_similarity_threshold`）直接返回缓存答案。

缓存按知识库组合隔离，key = 排序后的 kb_ids 拼接哈希；仅保留最近 N 条，
避免无限膨胀。命中失败（Redis 不可用、模型不可用）降级为「未命中」，
不影响主链路。
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from app.core.cache import get_redis
from app.core.settings import get_settings
from app.services.faq import cosine
from app.services.ingest.embedder import embed_texts

# 每个知识库组合最多缓存的问答条数
MAX_ENTRIES = 100
# 缓存 TTL（秒），过期自动清理
TTL_SECONDS = 24 * 3600

_CACHE_KEY_PREFIX = "qa_cache:"


@dataclass(slots=True)
class CacheHit:
    question: str
    answer: str
    score: float


def _key(kb_ids: list[str], version_signature: str = "") -> str:
    base = ",".join(sorted(kb_ids))
    return f"{_CACHE_KEY_PREFIX}{base}" + (f"@{version_signature}" if version_signature else "")


def version_signature(doc_versions: dict[str, int] | None) -> str:
    """把 {doc_id: active_version} 压成稳定签名，用于隔离不同版本的缓存答案。

    空/None 返回空串（无版本维度的调用方行为不变）。
    """
    if not doc_versions:
        return ""
    import hashlib

    payload = ";".join(f"{doc}={ver}" for doc, ver in sorted(doc_versions.items()))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _entries(kb_ids: list[str], version_signature: str = "") -> list[dict]:
    """读取缓存条目（新→旧），空或异常返回 []。"""
    try:
        redis = get_redis()
        raw = redis.get(_key(kb_ids, version_signature))
        if not raw:
            return []
        return json.loads(raw)
    except Exception:  # noqa: BLE001
        return []


def lookup(
    query: str, kb_ids: list[str], version_signature: str = ""
) -> CacheHit | None:
    """语义查找：query 与缓存问题相似度超过阈值则命中。"""
    cfg = get_settings()
    threshold = cfg.spec.faq.cache_similarity_threshold

    text = query.strip()
    if not text or not kb_ids:
        return None

    entries = _entries(kb_ids, version_signature)
    if not entries:
        return None

    try:
        query_vector = embed_texts([text])[0]["dense"]
        best: CacheHit | None = None
        for entry in entries:
            vector = entry.get("vector")
            if not vector:
                continue
            score = cosine(query_vector, vector)
            if best is None or score > best.score:
                best = CacheHit(
                    question=entry.get("question", ""),
                    answer=entry.get("answer", ""),
                    score=score,
                )
        if best is not None and best.score >= threshold:
            return best
        return None
    except Exception:  # noqa: BLE001
        return None


def store(
    query: str, answer: str, kb_ids: list[str], version_signature: str = ""
) -> None:
    """写入一条 (query, answer, vector) 到缓存，超出 MAX_ENTRIES 截断。"""
    text = query.strip()
    if not text or not answer or not kb_ids:
        return

    try:
        vector = embed_texts([text])[0]["dense"]
    except Exception:  # noqa: BLE001 - 编码失败不写缓存
        return

    entry = {"question": text, "answer": answer, "vector": vector}
    entries = [entry] + [e for e in _entries(kb_ids, version_signature) if e.get("question") != text]
    entries = entries[:MAX_ENTRIES]

    try:
        get_redis().setex(_key(kb_ids, version_signature), TTL_SECONDS, json.dumps(entries, ensure_ascii=False))
    except Exception:  # noqa: BLE001 - 写缓存失败静默
        return


def drop(kb_ids: list[str], version_signature: str = "") -> bool:
    """清空某知识库（+可选版本签名）的缓存；删除文档 / 重解析时调用。"""
    try:
        return bool(get_redis().delete(_key(kb_ids, version_signature)))
    except Exception:  # noqa: BLE001
        return False
