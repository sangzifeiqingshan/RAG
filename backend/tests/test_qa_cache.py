"""Redis 语义缓存单元测试。

通过 mock get_redis 与 embed_texts，验证 lookup 命中/未命中、store 去重截断、
以及 Redis 异常时的降级，不依赖真实 Redis 与模型。
"""

from __future__ import annotations

import json

import pytest
from app.services import qa_cache
from app.services.qa_cache import MAX_ENTRIES, lookup, store


class _FakeRedis:
    def __init__(self):
        self.data: dict[str, str] = {}

    def get(self, key):
        return self.data.get(key)

    def setex(self, key, ttl, value):
        self.data[key] = value


@pytest.fixture
def fake_redis(monkeypatch):
    fake = _FakeRedis()
    monkeypatch.setattr(qa_cache, "get_redis", lambda: fake)
    return fake


def _fake_embed(similar: bool):
    def _embed(texts):
        out = []
        for t in texts:
            # 用内容区分向量：含"数据库"的用 [1,0]，否则用 [0,1]
            out.append({"dense": [1.0, 0.0] if "数据库" in t else [0.0, 1.0], "sparse": {}})
        return out

    return _embed


def test_key_sorted_stable() -> None:
    assert qa_cache._key(["kb_a", "kb_b"]) == qa_cache._key(["kb_b", "kb_a"])


def test_lookup_hits_cached_similar_question(monkeypatch, fake_redis) -> None:
    from app.core.settings import get_settings

    cfg = get_settings()
    monkeypatch.setattr(cfg.spec.faq, "cache_similarity_threshold", 0.9)

    fake_redis.data[qa_cache._key(["kb_a"])] = json.dumps(
        [{"question": "数据库连接超时", "answer": "缓存答案", "vector": [1.0, 0.0]}]
    )
    monkeypatch.setattr(
        qa_cache, "embed_texts", lambda texts: [{"dense": [1.0, 0.0], "sparse": {}}]
    )

    hit = lookup("数据库连接超时", ["kb_a"])
    assert hit is not None
    assert hit.answer == "缓存答案"
    assert hit.score >= 0.9


def test_lookup_miss_when_no_cache(monkeypatch, fake_redis) -> None:
    monkeypatch.setattr(
        qa_cache, "embed_texts", lambda texts: [{"dense": [1.0, 0.0], "sparse": {}}]
    )
    assert lookup("任意问题", ["kb_a"]) is None


def test_lookup_miss_below_threshold(monkeypatch, fake_redis) -> None:
    from app.core.settings import get_settings

    cfg = get_settings()
    monkeypatch.setattr(cfg.spec.faq, "cache_similarity_threshold", 0.9)

    fake_redis.data[qa_cache._key(["kb_a"])] = json.dumps(
        [{"question": "旧问题", "answer": "旧答案", "vector": [0.0, 1.0]}]
    )
    # query 向量与缓存正交（相似度 0）
    monkeypatch.setattr(
        qa_cache, "embed_texts", lambda texts: [{"dense": [1.0, 0.0], "sparse": {}}]
    )

    assert lookup("新问题", ["kb_a"]) is None


def test_store_writes_and_dedupes(monkeypatch, fake_redis) -> None:
    monkeypatch.setattr(
        qa_cache, "embed_texts", lambda texts: [{"dense": [1.0, 0.0], "sparse": {}}]
    )
    store("数据库问题", "答案1", ["kb_a"])
    store("数据库问题", "答案2", ["kb_a"])  # 同问题去重，保留最新

    entries = json.loads(fake_redis.data[qa_cache._key(["kb_a"])])
    assert len(entries) == 1
    assert entries[0]["answer"] == "答案2"


def test_store_truncates_to_max(monkeypatch, fake_redis) -> None:
    monkeypatch.setattr(
        qa_cache, "embed_texts", lambda texts: [{"dense": [1.0, 0.0], "sparse": {}}]
    )
    for i in range(MAX_ENTRIES + 10):
        store(f"问题{i}", f"答案{i}", ["kb_a"])

    entries = json.loads(fake_redis.data[qa_cache._key(["kb_a"])])
    assert len(entries) == MAX_ENTRIES


def test_lookup_redis_error_degrades(monkeypatch) -> None:
    def _boom():
        raise RuntimeError("redis down")

    monkeypatch.setattr(qa_cache, "get_redis", _boom)
    assert lookup("问题", ["kb_a"]) is None


def test_store_empty_input_noop(monkeypatch, fake_redis) -> None:
    store("", "答案", ["kb_a"])
    store("问题", "", ["kb_a"])
    assert fake_redis.data == {}
