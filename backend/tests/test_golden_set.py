"""评测集数据定义单元测试。

验证 200 条 golden set 的完整性、唯一性、类型分布与字段约束，
不依赖任何基础设施。
"""

from __future__ import annotations

from app.services.eval.golden_set import (
    EASY_NEGATIVE,
    HARD_NEGATIVE,
    IN_DOMAIN,
    all_samples,
    ci_smoke_subset,
)


def test_total_is_200() -> None:
    assert len(all_samples()) == 200


def test_type_distribution() -> None:
    assert len(IN_DOMAIN) == 120
    assert len(HARD_NEGATIVE) == 50
    assert len(EASY_NEGATIVE) == 30


def test_qids_are_unique() -> None:
    ids = [sample.qid for sample in all_samples()]
    assert len(ids) == len(set(ids)), "存在重复编号"


def test_in_domain_has_ground_truth() -> None:
    for sample in IN_DOMAIN:
        assert sample.ground_truth.strip(), f"{sample.qid} 缺标准答案"
        assert sample.expected == "answer"


def test_negatives_expected_refuse() -> None:
    for sample in list(HARD_NEGATIVE) + list(EASY_NEGATIVE):
        assert sample.expected == "refuse"
        assert sample.ground_truth == ""


def test_smoke_subset_within_50() -> None:
    assert len(ci_smoke_subset()) <= 50
    assert len(ci_smoke_subset()) == 50


def test_smoke_covers_all_types() -> None:
    kinds = {sample.type for sample in ci_smoke_subset()}
    assert kinds == {"in_domain", "hard_negative", "easy_negative"}


def test_questions_nonempty() -> None:
    for sample in all_samples():
        assert sample.question.strip(), f"{sample.qid} 问题为空"
