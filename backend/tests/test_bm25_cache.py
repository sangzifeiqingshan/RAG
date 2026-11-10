"""BM25 索引缓存：跨请求复用 + 入库后失效。

背景：`retrieve()` 每次都会 new 一个 HybridRecall，缓存放实例上等于每问一次
重建一次索引（拉 1.6 万条 chunk + jieba 分词 + 建 BM25，实测 400–630ms）。
这里验证缓存真的跨实例复用，且入库/删除后能被正确清掉。
"""

from __future__ import annotations

import pytest
from app.services.retrieve.recall import HybridRecall, invalidate_bm25

ROWS = [
    {
        "chunk_id": "c1",
        "text": "员工出差住宿标准为每晚七百元",
        "doc_id": "d1",
        "parent_id": "p1",
        "page_no": 1,
    },
    {
        "chunk_id": "c2",
        "text": "年假按工龄计算，入职满一年五天",
        "doc_id": "d1",
        "parent_id": "p2",
        "page_no": 2,
    },
    # 语料太少时 rank_bm25 的 IDF 会退化为 0（df≈N），命中分数被压成 0，
    # 所以这里补几条无关文本，让「住宿」这类只在单文档出现的词拿到正 IDF。
    {
        "chunk_id": "c3",
        "text": "绩效等级分为优秀、良好、合格、待改进四档",
        "doc_id": "d2",
        "parent_id": "p3",
        "page_no": 1,
    },
    {
        "chunk_id": "c4",
        "text": "报销需在费用发生后三十日内提交发票",
        "doc_id": "d2",
        "parent_id": "p4",
        "page_no": 2,
    },
    {
        "chunk_id": "c5",
        "text": "试用期为三到六个月，由劳动合同约定",
        "doc_id": "d3",
        "parent_id": "p5",
        "page_no": 1,
    },
]


class _FakeClient:
    """只记录被查了几次，用来证明索引没有重建。"""

    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows
        self.queries = 0

    def query(self, **kwargs):  # noqa: ANN003, ANN201
        self.queries += 1
        return self.rows


def _recaller(rows: list[dict] | None = None) -> HybridRecall:
    recaller = object.__new__(HybridRecall)
    recaller.collection = "test_collection"
    recaller.client = _FakeClient(rows if rows is not None else ROWS)
    return recaller


@pytest.fixture(autouse=True)
def _clean_cache():
    invalidate_bm25()
    yield
    invalidate_bm25()


def test_index_reused_across_instances() -> None:
    first = _recaller()
    first._bm25_index("kb in ['a']")
    assert first.client.queries == 1

    # 新实例（模拟下一次请求）不应再拉一次语料
    second = _recaller()
    second._bm25_index("kb in ['a']")
    assert second.client.queries == 0


def test_different_expr_builds_separate_index() -> None:
    first = _recaller()
    first._bm25_index("kb in ['a']")
    first._bm25_index("kb in ['b']")
    assert first.client.queries == 2


def test_invalidate_forces_rebuild() -> None:
    first = _recaller()
    first._bm25_index("kb in ['a']")

    removed = invalidate_bm25()
    assert removed >= 1

    second = _recaller()
    second._bm25_index("kb in ['a']")
    assert second.client.queries == 1


def test_invalidate_single_collection_keeps_others() -> None:
    a = _recaller()
    a.collection = "kb_a"
    a._bm25_index("expr")
    b = _recaller()
    b.collection = "kb_b"
    b._bm25_index("expr")

    assert invalidate_bm25("kb_a") == 1

    again_a = _recaller()
    again_a.collection = "kb_a"
    again_a._bm25_index("expr")
    assert again_a.client.queries == 1

    again_b = _recaller()
    again_b.collection = "kb_b"
    again_b._bm25_index("expr")
    assert again_b.client.queries == 0


def test_bm25_search_hits_matching_chunk() -> None:
    recaller = _recaller()
    hits = recaller.bm25_search("住宿标准", "expr", top_k=2)
    assert hits
    assert hits[0].chunk_id == "c1"


def test_empty_corpus_returns_no_hits() -> None:
    recaller = _recaller(rows=[])
    assert recaller.bm25_search("住宿标准", "expr", top_k=2) == []
