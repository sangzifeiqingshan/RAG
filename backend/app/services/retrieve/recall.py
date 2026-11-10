"""三路召回：Milvus 稠密、Milvus 稀疏、本地 BM25。"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from functools import lru_cache

import jieba
from pymilvus import MilvusClient
from rank_bm25 import BM25Okapi

from app.core.settings import get_settings

# BM25 索引缓存放模块级：`retrieve()` 每次都会 new 一个 HybridRecall，
# 缓存放实例上等于每问一次重建一次索引（拉 1.6 万条 chunk + jieba 分词
# + 建 BM25），实测 400–630ms，是检索段里最大的一块固定开销。
# 键用 (collection, expr)：同一知识库的过滤表达式相同，可跨请求复用。
_BM25_CACHE: dict[tuple[str, str], tuple[BM25Okapi, list[dict]]] = {}
_BM25_LOCK = threading.Lock()
# 每个 collection 最多保留 4 种 expr（多知识库切换时不至于无限增长）
_BM25_MAX_EXPR = 4


def invalidate_bm25(collection: str | None = None) -> int:
    """清空 BM25 缓存，返回清掉的条目数。

    入库、删除文档、删除知识库之后必须调用，否则新写入的 chunk 搜不到
    （缓存里是旧语料建出来的索引）。
    """
    with _BM25_LOCK:
        if collection is None:
            removed = len(_BM25_CACHE)
            _BM25_CACHE.clear()
            return removed
        keys = [key for key in _BM25_CACHE if key[0] == collection]
        for key in keys:
            _BM25_CACHE.pop(key, None)
        return len(keys)


@dataclass(slots=True)
class RecallHit:
    chunk_id: str
    score: float
    text: str = ""
    doc_id: str = ""
    parent_id: str = ""
    page_no: int = 1


class HybridRecall:
    """三路召回器。BM25 语料按 (collection, expr) 缓存，跨请求复用。"""

    def __init__(self, collection: str | None = None) -> None:
        cfg = get_settings()
        self.collection = collection or cfg.collection_name
        self.client = MilvusClient(uri=cfg.milvus.uri, timeout=cfg.milvus.timeout_s)

    def close(self) -> None:
        self.client.close()

    # ---------- 稠密 ----------
    def dense_search(self, vector: list[float], expr: str, top_k: int) -> list[RecallHit]:
        results = self.client.search(
            collection_name=self.collection,
            data=[vector],
            anns_field="dense",
            filter=expr,
            limit=top_k,
            output_fields=["text", "doc_id", "parent_id", "page_no"],
            search_params={"metric_type": "IP", "params": {"ef": 64}},
        )
        return self._to_hits(results)

    # ---------- 稀疏 ----------
    def sparse_search(
        self, sparse_vector: dict[int, float], expr: str, top_k: int
    ) -> list[RecallHit]:
        if not sparse_vector:
            return []
        results = self.client.search(
            collection_name=self.collection,
            data=[sparse_vector],
            anns_field="sparse",
            filter=expr,
            limit=top_k,
            output_fields=["text", "doc_id", "parent_id", "page_no"],
            search_params={"metric_type": "IP"},
        )
        return self._to_hits(results)

    # ---------- BM25 ----------
    def _bm25_index(self, expr: str) -> tuple[BM25Okapi, list[dict]]:
        key = (self.collection, expr)
        cached = _BM25_CACHE.get(key)
        if cached is not None:
            return cached

        rows = self.client.query(
            collection_name=self.collection,
            filter=expr,
            output_fields=["chunk_id", "text", "doc_id", "parent_id", "page_no"],
            limit=16384,
            consistency_level="Strong",
        )
        if not rows:
            empty = BM25Okapi([[""]])
            self._store(key, (empty, []))
            return empty, []

        tokenized = [jieba.lcut(row["text"]) for row in rows]
        index = BM25Okapi(tokenized)
        self._store(key, (index, rows))
        return index, rows

    @staticmethod
    def _store(key: tuple[str, str], value: tuple[BM25Okapi, list[dict]]) -> None:
        """写入模块级缓存，同一 collection 的 expr 数超限时淘汰最旧的一条。"""
        with _BM25_LOCK:
            same = [item for item in _BM25_CACHE if item[0] == key[0]]
            if len(same) >= _BM25_MAX_EXPR and key not in _BM25_CACHE:
                _BM25_CACHE.pop(same[0], None)
            _BM25_CACHE[key] = value

    def bm25_search(self, query: str, expr: str, top_k: int) -> list[RecallHit]:
        index, rows = self._bm25_index(expr)
        if not rows:
            return []

        tokens = jieba.lcut(query)
        scores = index.get_scores(tokens)
        ranked = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)[:top_k]
        return [
            RecallHit(
                chunk_id=rows[i]["chunk_id"],
                score=float(scores[i]),
                text=rows[i]["text"],
                doc_id=rows[i]["doc_id"],
                parent_id=rows[i]["parent_id"],
                page_no=rows[i]["page_no"],
            )
            for i in ranked
            if scores[i] > 0
        ]

    # ---------- 工具 ----------
    @staticmethod
    def _to_hits(results) -> list[RecallHit]:  # noqa: ANN001
        hits: list[RecallHit] = []
        if not results:
            return hits
        for item in results[0]:
            entity = item.get("entity", {}) or {}
            hits.append(
                RecallHit(
                    chunk_id=str(item.get("id")),
                    score=float(item.get("distance", 0.0)),
                    text=entity.get("text", ""),
                    doc_id=entity.get("doc_id", ""),
                    parent_id=entity.get("parent_id", ""),
                    page_no=int(entity.get("page_no", 1) or 1),
                )
            )
        return hits


@lru_cache(maxsize=1)
def _jieba_warmup() -> bool:
    jieba.initialize()
    return True


def warmup_tokenizer() -> None:
    _jieba_warmup()
