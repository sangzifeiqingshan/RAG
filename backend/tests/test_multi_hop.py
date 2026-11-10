"""多跳检索编排单元测试。

通过 mock 底层 retrieve 与 plan_hop2，验证合并去重与降级回退逻辑，
不依赖 Milvus 与大模型。
"""

from __future__ import annotations

import app.services.generate.hop as hop_module
import app.services.retrieve.pipeline as pipeline
from app.services.retrieve.filters import UserContext
from app.services.retrieve.pipeline import Context, RetrievalResult, retrieve_multi_hop


def _ctx(parent_id: str, text: str = "", score: float = 0.8) -> Context:
    return Context(
        parent_id=parent_id,
        doc_id="d1",
        page_no=1,
        text=text,
        score=score,
        char_start=0,
        char_end=len(text),
    )


def _result(*contexts: Context, refused: bool = False) -> RetrievalResult:
    return RetrievalResult(contexts=list(contexts), refused=refused)


def test_no_hop_when_plan_returns_empty(monkeypatch) -> None:
    ctx = UserContext(tenant_id="t1", kb_ids=["kb_a"])
    monkeypatch.setattr(pipeline, "retrieve", lambda *a, **k: _result(_ctx("p1")))
    monkeypatch.setattr(hop_module, "plan_hop2", lambda *a, **k: [])

    result = retrieve_multi_hop("问题", ctx)
    assert [c.parent_id for c in result.contexts] == ["p1"]


def test_hop_merges_and_dedupes(monkeypatch) -> None:
    ctx = UserContext(tenant_id="t1", kb_ids=["kb_a"])

    calls: list[str] = []

    def _fake_retrieve(query, *a, **k):
        calls.append(query)
        if query == "首轮问题":
            return _result(_ctx("p1"), _ctx("p2"))
        return _result(_ctx("p2"), _ctx("p3"))  # p2 重复，p3 新增

    monkeypatch.setattr(pipeline, "retrieve", _fake_retrieve)
    monkeypatch.setattr(hop_module, "plan_hop2", lambda *a, **k: ["子查询"])

    result = retrieve_multi_hop("首轮问题", ctx)
    assert [c.parent_id for c in result.contexts] == ["p1", "p2", "p3"]
    assert calls == ["首轮问题", "子查询"]


def test_no_hop_when_first_refused(monkeypatch) -> None:
    ctx = UserContext(tenant_id="t1", kb_ids=["kb_a"])
    monkeypatch.setattr(pipeline, "retrieve", lambda *a, **k: _result(refused=True))
    monkeypatch.setattr(hop_module, "plan_hop2", lambda *a, **k: ["不应发生"])

    result = retrieve_multi_hop("问题", ctx)
    assert result.refused is True
    assert result.contexts == []


def test_hop_failure_falls_back_to_first(monkeypatch) -> None:
    ctx = UserContext(tenant_id="t1", kb_ids=["kb_a"])
    monkeypatch.setattr(pipeline, "retrieve", lambda *a, **k: _result(_ctx("p1")))

    def _boom(*a, **k):
        raise RuntimeError("判定失败")

    monkeypatch.setattr(hop_module, "plan_hop2", _boom)

    result = retrieve_multi_hop("问题", ctx)
    assert [c.parent_id for c in result.contexts] == ["p1"]


def test_empty_subquery_result_keeps_first(monkeypatch) -> None:
    ctx = UserContext(tenant_id="t1", kb_ids=["kb_a"])

    def _fake_retrieve(query, *a, **k):
        if query == "首轮问题":
            return _result(_ctx("p1"))
        return _result()  # 子查询空召回

    monkeypatch.setattr(pipeline, "retrieve", _fake_retrieve)
    monkeypatch.setattr(hop_module, "plan_hop2", lambda *a, **k: ["子查询"])

    result = retrieve_multi_hop("首轮问题", ctx)
    assert [c.parent_id for c in result.contexts] == ["p1"]
