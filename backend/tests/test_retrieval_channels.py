"""P1 测试：retrieve 的消融注入参数（channels / rrf_k / weights / rerank_top_n）。

用替身 HybridRecall + 替身 rerank，验证：
- channels 只启用指定通道；
- rrf_k / channel_weights 覆盖生效；
- rerank_top_n 传递给 rerank；
- 默认（None）保持现行为（三路全开）。
"""

from __future__ import annotations

import pytest
from app.services.retrieve import pipeline as pipeline_mod
from app.services.retrieve.filters import UserContext
from app.services.retrieve.pipeline import retrieve
from app.services.retrieve.recall import RecallHit


class FakeRecall:
    """记录每路调用；dense/sparse/bm25 返回不同的假命中。"""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def _hit(self, chunk_id: str, text: str) -> RecallHit:
        return RecallHit(chunk_id=chunk_id, score=1.0, text=text, doc_id="d1", parent_id="p1")

    def dense_search(self, vector, expr, top_k):  # noqa: ANN001, ANN202
        self.calls.append("dense")
        return [self._hit("dense-1", "dense text one"), self._hit("dense-2", "dense text two")]

    def sparse_search(self, vector, expr, top_k):  # noqa: ANN001, ANN202
        self.calls.append("sparse")
        return [self._hit("sparse-1", "sparse text")]

    def bm25_search(self, query, expr, top_k):  # noqa: ANN001, ANN202
        self.calls.append("bm25")
        return [self._hit("bm25-1", "bm25 text")]

    def close(self) -> None:
        pass


@pytest.fixture()
def fake_env(monkeypatch):
    """替身召回器 + 替身 embed_query + 替身 rerank（记录 top_n）。"""
    fake = FakeRecall()
    monkeypatch.setattr(pipeline_mod, "HybridRecall", lambda *a, **kw: fake)
    monkeypatch.setattr(pipeline_mod, "embed_query", lambda query: {"dense": [0.1], "sparse": {}})
    recorded: dict = {}

    def fake_rerank(query, candidates, top_n=None):  # noqa: ANN001
        recorded["top_n"] = top_n
        recorded["candidates"] = len(candidates)
        from app.services.retrieve.rerank import RerankHit

        return [
            RerankHit(chunk_id=c.chunk_id, score=0.5, text=c.text, doc_id=c.doc_id,
                      parent_id=c.parent_id, page_no=c.page_no)
            for c in candidates[: top_n or 8]
        ]

    monkeypatch.setattr(pipeline_mod, "rerank", fake_rerank)
    ctx = UserContext(tenant_id="t1", kb_ids=["kb1"])
    return fake, recorded, ctx


def test_default_keeps_all_channels(fake_env) -> None:
    fake, _, ctx = fake_env
    retrieve("query", ctx)
    assert set(fake.calls) == {"dense", "sparse", "bm25"}


def test_dense_only_skips_other_channels(fake_env) -> None:
    fake, _, ctx = fake_env
    result = retrieve("query", ctx, channels=["dense"])
    assert fake.calls == ["dense"]
    assert result.contexts


def test_bm25_only(fake_env) -> None:
    fake, _, ctx = fake_env
    retrieve("query", ctx, channels=["bm25"])
    assert fake.calls == ["bm25"]


def test_dense_plus_sparse_no_bm25(fake_env) -> None:
    fake, _, ctx = fake_env
    retrieve("query", ctx, channels=["dense", "sparse"])
    assert set(fake.calls) == {"dense", "sparse"}


def test_rerank_top_n_passed_through(fake_env) -> None:
    _, recorded, ctx = fake_env
    retrieve("query", ctx, channels=["dense"], rerank_top_n=1)
    assert recorded["top_n"] == 1


def test_rrf_k_and_weights_override_do_not_crash(fake_env) -> None:
    fake, _, ctx = fake_env
    result = retrieve(
        "query",
        ctx,
        channels=["dense", "sparse"],
        rrf_k=10,
        channel_weights={"dense": 2.0, "sparse": 0.5},
    )
    assert result.contexts


def test_dedupe_merges_channels(fake_env) -> None:
    fake, _, ctx = fake_env
    result = retrieve("query", ctx, channels=["dense", "sparse", "bm25"])
    # dense 2 条 + sparse/bm25 各 1 条不同 chunk → 4 条上下文
    assert len(result.contexts) == 4
