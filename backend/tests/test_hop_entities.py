"""实体抽取与多跳判定单元测试。"""

from __future__ import annotations

from app.services.generate.entities import (
    _parse_llm_entities,
    _rule_entities,
    all_miss,
    check_entities,
    extract_entities,
)
from app.services.generate.hop import _parse_queries, plan_hop2, should_hop
from app.services.retrieve.pipeline import Context

# ------------------------------------------------------------------ 实体抽取


def test_parse_llm_entities_from_json_list() -> None:
    assert _parse_llm_entities('[{"name": "智能门锁"}, {"name": "qwen-max"}]') == [
        "智能门锁",
        "qwen-max",
    ]


def test_parse_llm_entities_from_string_list() -> None:
    assert _parse_llm_entities('["智能门锁", "Milvus"]') == ["智能门锁", "Milvus"]


def test_parse_llm_entities_strips_code_fence() -> None:
    raw = '```json\n[{"name": "员工手册"}]\n```'
    assert _parse_llm_entities(raw) == ["员工手册"]


def test_parse_llm_entities_bad_json_returns_empty() -> None:
    assert _parse_llm_entities("这不是 JSON") == []


def test_rule_entities_extracts_quoted_and_alnum() -> None:
    names = _rule_entities("「智能门锁」的接口限流是多少，用 qwen-max 吗")
    assert "智能门锁" in names
    assert "qwen-max" in names


def test_rule_entities_dedupes_and_caps() -> None:
    names = _rule_entities("a b c d e f g h")
    assert len(names) <= 5


def test_extract_entities_rule_fallback_when_no_llm() -> None:
    # 传入 llm=None 时应降级规则抽取，不报错
    names = extract_entities(
        "《员工手册》里的年假怎么算", llm=lambda *a, **k: (_ for _ in ()).throw(RuntimeError())
    )
    assert "员工手册" in names


def test_check_entities_marks_hits() -> None:
    entities = check_entities(["年休假", "期权"], "员工手册规定年休假五天")
    assert entities[0].hit is True
    assert entities[1].hit is False


def test_all_miss() -> None:
    assert all_miss(check_entities(["期权", "股票"], "员工手册规定年休假")) is True
    assert all_miss(check_entities(["年休假"], "员工手册规定年休假")) is False
    assert all_miss([]) is False


# ------------------------------------------------------------------ 多跳判定


def test_parse_queries_from_json() -> None:
    assert _parse_queries('["二次查询一", "二次查询二"]') == ["二次查询一", "二次查询二"]


def test_parse_queries_caps_at_two() -> None:
    assert len(_parse_queries('["a", "b", "c", "d"]')) == 2


def test_parse_queries_empty_json() -> None:
    assert _parse_queries("[]") == []


def test_parse_queries_bad_json() -> None:
    assert _parse_queries("随便说点什么") == []


def _ctx(text: str, score: float = 0.8) -> Context:
    return Context(
        parent_id="p1",
        doc_id="d1",
        page_no=1,
        text=text,
        score=score,
        char_start=0,
        char_end=len(text),
    )


def test_plan_hop2_empty_contexts_no_hop() -> None:
    assert plan_hop2("问题", []) == []


def test_plan_hop2_no_llm_no_hop() -> None:
    assert plan_hop2("问题", [_ctx("证据")], llm=None) == []


def test_plan_hop2_llm_failure_no_hop() -> None:
    def _boom(*a, **k):
        raise RuntimeError("上游超时")

    assert plan_hop2("问题", [_ctx("证据")], llm=_boom) == []


def test_plan_hop2_returns_queries() -> None:
    def _fake_llm(*a, **k):
        return '["查一下第二供应商的进度"]'

    assert plan_hop2("第二供应商什么时候到位", [_ctx("证据")], llm=_fake_llm) == [
        "查一下第二供应商的进度"
    ]


# ------------------------------------------------------------------ 多跳规则闸


def test_should_hop_skips_short_single_intent() -> None:
    # 短且无并列词：子查询只会是原问句的同义改写，判定纯亏延迟
    assert should_hop("试用期多久") is False
    assert should_hop("报销需要哪些材料") is False


def test_should_hop_keeps_short_but_compound() -> None:
    # 短但有并列/比较词，可能真需要跨文档补全
    assert should_hop("年假和病假怎么算") is True
    assert should_hop("出差住宿与交通标准") is True


def test_should_hop_keeps_long_question() -> None:
    assert should_hop("第二供应商什么时候到位") is True


def test_should_hop_empty_is_false() -> None:
    assert should_hop("   ") is False


def test_plan_hop2_gate_skips_llm_call() -> None:
    """规则闸命中时不该产生任何模型调用。"""

    calls: list[int] = []

    def _fake_llm(*a, **k):
        calls.append(1)
        return '["不该被调用"]'

    assert plan_hop2("试用期多久", [_ctx("证据")], llm=_fake_llm) == []
    assert calls == []


def test_plan_hop2_uses_fast_model(monkeypatch) -> None:
    """判定必须走配置里的快模型，而不是生成用的 qwen-max。"""
    seen: dict[str, str] = {}

    def _fake_llm(*a, **k):
        seen["model"] = k.get("model", "")
        return "[]"

    plan_hop2("第二供应商什么时候到位以及备选方案", [_ctx("证据")], llm=_fake_llm)
    assert seen["model"] == "qwen-turbo"


def test_plan_hop2_disabled_returns_empty(monkeypatch) -> None:
    from app.core.settings import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings.spec.retriever.hop, "enabled", False, raising=False)

    def _fake_llm(*a, **k):
        raise AssertionError("关闭后不应调用模型")

    assert plan_hop2("第二供应商什么时候到位", [_ctx("证据")], llm=_fake_llm) == []
