"""引用解析与校验单元测试。"""

from __future__ import annotations

from app.services.generate.citation import citation_payload, resolve_citations
from app.services.retrieve.pipeline import Context


def contexts() -> list[Context]:
    return [
        Context(
            parent_id="d1#p1",
            doc_id="d1",
            page_no=3,
            text="混合检索通过 RRF 合并三路召回结果。" * 20,
            score=0.92,
            char_start=0,
            char_end=100,
        ),
        Context(
            parent_id="d2#p1",
            doc_id="d2",
            page_no=7,
            text="父子分块用小分块建索引。" * 20,
            score=0.81,
            char_start=0,
            char_end=80,
        ),
    ]


def test_valid_citation_mapped() -> None:
    report = resolve_citations("混合检索用 RRF 合并[[1]]。", contexts())
    assert len(report.citations) == 1
    assert report.citations[0].index == 1
    assert report.citations[0].doc_id == "d1"
    assert report.citations[0].page_no == 3
    assert report.invalid_indices == []


def test_out_of_range_index_removed_from_answer() -> None:
    report = resolve_citations("结论甲[[5]]。结论乙[[1]]。", contexts())
    assert "[[5]]" not in report.answer
    assert "[[1]]" in report.answer
    assert report.invalid_indices == [5]
    assert len(report.citations) == 1


def test_duplicate_index_counted_once() -> None:
    report = resolve_citations("甲[[1]]。乙[[1]]。", contexts())
    assert len(report.citations) == 1


def test_coverage_all_sentences_cited() -> None:
    report = resolve_citations("甲[[1]]。乙[[2]]。", contexts())
    assert report.coverage == 1.0
    assert report.unsourced is False


def test_coverage_partial_marks_unsourced() -> None:
    report = resolve_citations("甲[[1]]。乙没有引用。丙也没有。", contexts())
    assert report.coverage < 0.5
    assert report.unsourced is True


def test_answer_without_citation_is_unsourced() -> None:
    report = resolve_citations("这是一段没有任何引用的回答。", contexts())
    assert report.citations == []
    assert report.unsourced is True


def test_quote_truncated_to_preview_length() -> None:
    report = resolve_citations("结论[[1]]。", contexts())
    assert len(report.citations[0].quote) <= 160


def test_payload_shape() -> None:
    report = resolve_citations("结论[[1]]。", contexts())
    payload = citation_payload(report)
    assert payload[0]["index"] == 1
    assert set(payload[0]) == {"index", "doc_id", "parent_id", "page_no", "score", "quote"}


def test_marker_after_period_merges_into_sentence() -> None:
    """LLM 常把引用写在句号后，不能因此把标记算成独立句子。"""
    report = resolve_citations("系统使用的向量库是Milvus。[[1]]", contexts())
    assert report.coverage == 1.0
    assert report.unsourced is False
    assert len(report.citations) == 1


def test_mixed_marker_positions_count_once() -> None:
    """标记写在句号前还是句号后，都算这段内容有据。"""
    before = resolve_citations("结论甲[[1]]。", contexts())
    after = resolve_citations("结论甲。[[1]]", contexts())
    assert before.coverage == after.coverage == 1.0

    # 两处标记都在，最后一个标记之前的内容全部算已溯源
    mixed = resolve_citations("结论甲。[[1]]结论乙[[2]]。", contexts())
    assert mixed.coverage == 1.0
    assert len(mixed.citations) == 2


def test_trailing_citation_covers_list_block() -> None:
    """整表只在末项标注一次是合法写法，不能判为未溯源。"""
    answer = (
        "对话页面支持以下功能：\n\n"
        "- 用户可以选择一个或多个知识库。\n"
        "- 支持新建对话session。\n"
        "- 可以调整推理参数。[[1]]"
    )
    report = resolve_citations(answer, contexts())
    assert report.coverage == 1.0
    assert report.unsourced is False


def test_leadin_sentence_not_counted() -> None:
    """以冒号结尾的引导句不承载事实，不计入分母。"""
    report = resolve_citations("注册需要填写以下字段：\n- 账号\n- 密码[[1]]", contexts())
    assert report.coverage == 1.0


def test_leadin_with_citation_is_counted() -> None:
    """引导句自身带引用时不能被丢弃。"""
    report = resolve_citations("评分包含以下维度：\n1. 技术难度\n2. 完成度[[1]]", contexts())
    assert report.coverage == 1.0
    assert len(report.citations) == 1


def test_content_after_last_citation_is_unsourced() -> None:
    """引用之后继续自由发挥，是真正需要提醒用户的形态。"""
    report = resolve_citations("甲有据[[1]]。乙是模型自行补充的说法。", contexts())
    assert report.coverage == 0.5
    assert report.unsourced is False

    tail = resolve_citations("甲有据[[1]]。乙补充。丙也补充。丁还补充。", contexts())
    assert tail.coverage == 0.25
    assert tail.unsourced is True


def test_markdown_heading_not_counted() -> None:
    """Markdown 标题只是标签，不承载事实，不计入分母。"""
    answer = (
        "### 用法用量\n\n"
        "- 成人一次1片，一日2次。\n"
        "- 连续用药不超过14天。\n\n"
        "### 禁忌\n\n"
        "- 妊娠期妇女禁用。[[1]]"
    )
    report = resolve_citations(answer, contexts())
    assert report.coverage == 1.0


def test_multi_section_answer_cited_once_at_tail() -> None:
    """多小节答案在末尾统一标注一次，是模型的常见写法，不能判为未溯源。"""
    answer = (
        "### 鉴权\n\n"
        "- 请求头携带 Bearer 令牌。\n"
        "- 令牌有效期 7200 秒。\n\n"
        "### 限流\n\n"
        "- 默认每秒 100 次请求。\n"
        "- 超出返回 429 并带 Retry-After。[[1]]"
    )
    report = resolve_citations(answer, contexts())
    assert report.coverage == 1.0
    assert report.unsourced is False
