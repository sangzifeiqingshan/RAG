"""P3 测试：多跳护栏（轮数上限 / 循环检测 / 字符预算 / 逐轮追踪）与检索路由规则。"""

from __future__ import annotations

import pytest
from app.services.retrieve import pipeline as pipeline_mod
from app.services.retrieve.pipeline import Context, RetrievalResult, retrieve_multi_hop


def ctx(parent_id: str, text: str = "内容", score: float = 0.5) -> Context:
    return Context(parent_id=parent_id, doc_id="d", page_no=1, text=text, score=score,
                   char_start=0, char_end=len(text))


@pytest.fixture()
def fake_pipeline(monkeypatch):
    """替身 retrieve：记录每次调用；plan_hop2 可编程。"""
    calls: list[str] = []
    plan_results: list[list[str]] = []  # 每次规划调用返回的子查询（队列弹出）

    def make_ctx(index: int) -> Context:
        return Context(parent_id=f"p-{index}", doc_id="d", page_no=1,
                       text=f"证据-{index}", score=0.5, char_start=0, char_end=8)

    def fake_retrieve(query, ctx, filters=None, mode=None, **kwargs):
        calls.append(query)
        # 每个查询返回 1 条不同 parent 的上下文
        return RetrievalResult(
            contexts=[make_ctx(len(calls))],
            rerank_top1=0.5,
        )

    def fake_plan(query, contexts, llm=None):
        return plan_results.pop(0) if plan_results else []

    monkeypatch.setattr(pipeline_mod, "retrieve", fake_retrieve)
    monkeypatch.setattr(
        "app.services.generate.hop.plan_hop2", fake_plan, raising=False
    )
    # retrieve_multi_hop 内部是延迟 import plan_hop2，所以直接 patch 源模块
    import app.services.generate.hop as hop_mod

    monkeypatch.setattr(hop_mod, "plan_hop2", fake_plan)
    return calls, plan_results


def test_max_rounds_limits_extra_retrievals(fake_pipeline) -> None:
    calls, plan_results = fake_pipeline
    plan_results.extend([["子查询A"], ["子查询B"], ["子查询C"]])

    result = retrieve_multi_hop("主问题", UserContextStub(), max_rounds=2)

    # 首轮 1 次 + 最多 2 轮（每轮 1 条子查询）
    assert len(calls) == 3
    assert len(result.hop_trace) == 2
    assert result.hop_trace[0]["round"] == 1


def test_loop_detection_skips_repeated_sub_queries(fake_pipeline) -> None:
    calls, plan_results = fake_pipeline
    plan_results.extend([["同样的子查询"], ["同样的子查询"], ["同样的子查询"]])

    result = retrieve_multi_hop("主问题", UserContextStub(), max_rounds=3)

    # 第 2/3 轮的子查询与第 1 轮相同 → 循环检测终止
    assert len(calls) == 2  # 首轮 + 1 次子查询
    assert len(result.hop_trace) == 1


def test_char_budget_stops_appending(fake_pipeline) -> None:
    calls, plan_results = fake_pipeline
    plan_results.extend([["子查询A"], ["子查询B"]])

    result = retrieve_multi_hop(
        "主问题", UserContextStub(), max_rounds=2, char_budget=10
    )

    # 每条证据 ~5 字，合并超过 10 字即停
    assert any(item.get("round") == "budget_stop" for item in result.hop_trace)


def test_first_refusal_returns_immediately(fake_pipeline) -> None:
    calls, _ = fake_pipeline

    def refused_retrieve(query, ctx, filters=None, mode=None, **kwargs):
        return RetrievalResult(contexts=[], refused=True, answerability="no_evidence")

    import app.services.retrieve.pipeline as p

    p.retrieve = refused_retrieve
    result = retrieve_multi_hop("主问题", UserContextStub(), max_rounds=2)
    assert result.refused
    assert result.hop_trace == []


def test_trace_records_rounds(fake_pipeline) -> None:
    calls, plan_results = fake_pipeline
    plan_results.extend([["子查询A", "子查询B"]])

    result = retrieve_multi_hop("主问题", UserContextStub())

    assert result.hop_trace[0]["sub_queries"] == ["子查询A", "子查询B"]
    assert result.hop_trace[0]["added"] == 2


# ---------- 检索路由规则 ----------


def test_route_rules():
    from app.services.retrieve.routing import plan_strategy

    assert plan_strategy("对比 East 和 West 的 Q1 数据")["strategy"] == "multi_hop"
    assert plan_strategy("Which region has higher Q1, East or West?")["strategy"] == "multi_hop"
    assert plan_strategy("East 还是 West 更高？")["strategy"] == "multi_hop"
    assert plan_strategy("R&D 的预算金额是多少？")["channels"] == ["bm25", "dense"]
    assert plan_strategy("公司差旅制度是什么")["strategy"] == "normal"


def UserContextStub():
    from app.services.retrieve.filters import UserContext

    return UserContext(tenant_id="t1", kb_ids=["kb1"])
