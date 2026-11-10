"""多跳合并后的上下文裁剪：文本去重 + 按分数收敛。

背景：二次检索的子查询常是原问句的同义改写，召回的是内容高度重叠但
parent_id 不同的段落。按 parent_id 去重拦不住，prompt 里就塞进好几段
近乎一样的文字——prefill 变慢，真正有用的证据还被预算挤掉。
"""

from __future__ import annotations

from app.services.retrieve.pipeline import Context, cap_by_score, dedupe_contexts

BASE = (
    "员工出差住宿费实行分级限额管理，根据职级和城市等级确定具体报销额度。"
    "一线城市 P4 及以下每晚四百元，P5 至 P7 每晚六百元，P8 及以上每晚八百元。"
)


def _ctx(text: str, score: float, parent_id: str = "p1") -> Context:
    return Context(
        parent_id=parent_id,
        doc_id="d1",
        page_no=1,
        text=text,
        score=score,
        char_start=0,
        char_end=len(text),
    )


def test_dedupe_drops_near_identical_text() -> None:
    # 同一段话换个开头，实际内容几乎一致 —— 应当只留一条
    near_dup = "根据制度，" + BASE
    kept = dedupe_contexts([_ctx(BASE, 0.9, "p1"), _ctx(near_dup, 0.7, "p2")])
    assert [item.parent_id for item in kept] == ["p1"]


def test_dedupe_keeps_different_content() -> None:
    other = "市内交通凭票实报实销，单日上限一百元；城际出行优先选择高铁二等座。"
    kept = dedupe_contexts([_ctx(BASE, 0.9, "p1"), _ctx(other, 0.8, "p2")])
    assert len(kept) == 2


def test_dedupe_keeps_first_occurrence_order() -> None:
    other = "餐费按自然日计算，每人每天一百元，凭发票报销。"
    kept = dedupe_contexts([_ctx(BASE, 0.5, "p1"), _ctx(other, 0.9, "p2")])
    assert [item.parent_id for item in kept] == ["p1", "p2"]


def test_dedupe_handles_empty_and_tiny_text() -> None:
    assert dedupe_contexts([]) == []
    kept = dedupe_contexts([_ctx("", 0.1, "p1"), _ctx("短", 0.1, "p2")])
    assert len(kept) == 2


def test_cap_keeps_top_scores_but_original_order() -> None:
    contexts = [
        _ctx("甲", 0.1, "p1"),
        _ctx("乙", 0.9, "p2"),
        _ctx("丙", 0.5, "p3"),
    ]
    capped = cap_by_score(contexts, 2)
    # 保留分数最高的 p2、p3，但返回顺序仍按原顺序，引用编号才稳定
    assert [item.parent_id for item in capped] == ["p2", "p3"]


def test_cap_noop_when_within_limit() -> None:
    contexts = [_ctx("甲", 0.1, "p1")]
    assert cap_by_score(contexts, 8) == contexts


def test_cap_zero_limit_returns_all() -> None:
    contexts = [_ctx("甲", 0.1, "p1"), _ctx("乙", 0.2, "p2")]
    assert len(cap_by_score(contexts, 0)) == 2
