"""TaskSpec 校验规则单元测试。"""

from __future__ import annotations

import copy

import pytest
import yaml
from app.core.settings import BASE_DIR
from app.schemas.task_spec import SpecValidationError, TaskSpec
from pydantic import ValidationError

SPEC_PATH = BASE_DIR / "config" / "task_spec.yaml"


@pytest.fixture
def raw_spec() -> dict:
    return yaml.safe_load(SPEC_PATH.read_text(encoding="utf-8"))


def test_load_example_spec() -> None:
    spec = TaskSpec.load(SPEC_PATH)
    assert spec.task_id == "xinglan_rag_v1"
    assert spec.generator.model == "qwen-max"
    assert spec.retriever.mode == "hybrid"
    assert spec.retriever.fusion == "rrf"
    assert spec.retriever.rrf_k == 60
    assert spec.retriever.top_k.final == 8
    assert spec.chunk_strategy.type == "parent_child"
    assert spec.access_control.filter_injection == "pre_filter"
    assert spec.citation_required == "paragraph"


def test_load_missing_file_raises() -> None:
    with pytest.raises(SpecValidationError, match="不存在"):
        TaskSpec.load(BASE_DIR / "config" / "not_exists.yaml")


def test_load_invalid_yaml_raises(tmp_path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text("task_id: [unclosed", encoding="utf-8")
    with pytest.raises(SpecValidationError, match="YAML 解析失败"):
        TaskSpec.load(bad)


def test_load_violation_wrapped_as_spec_error(tmp_path, raw_spec) -> None:
    raw_spec["task_id"] = "Bad-Id"
    bad = tmp_path / "bad.yaml"
    bad.write_text(yaml.safe_dump(raw_spec, allow_unicode=True), encoding="utf-8")
    with pytest.raises(SpecValidationError, match="task_id"):
        TaskSpec.load(bad)


def test_task_id_pattern_invalid(raw_spec) -> None:
    raw_spec["task_id"] = "1abc"
    with pytest.raises(ValidationError):
        TaskSpec.model_validate(raw_spec)


def test_missing_required_field(raw_spec) -> None:
    broken = copy.deepcopy(raw_spec)
    broken.pop("retriever")
    with pytest.raises(ValidationError) as exc:
        TaskSpec.model_validate(broken)
    assert "retriever" in str(exc.value)


def test_extra_field_forbidden(raw_spec) -> None:
    raw_spec["unknown_key"] = 1
    with pytest.raises(ValidationError):
        TaskSpec.model_validate(raw_spec)


def test_parent_size_too_small(raw_spec) -> None:
    raw_spec["chunk_strategy"]["parent_size"] = 400
    with pytest.raises(ValidationError, match="parent_size"):
        TaskSpec.model_validate(raw_spec)


def test_child_overlap_not_less_than_child_size(raw_spec) -> None:
    raw_spec["chunk_strategy"]["child_overlap"] = 300
    with pytest.raises(ValidationError, match="child_overlap"):
        TaskSpec.model_validate(raw_spec)


def test_child_size_out_of_range(raw_spec) -> None:
    raw_spec["chunk_strategy"]["child_size"] = 2048
    with pytest.raises(ValidationError):
        TaskSpec.model_validate(raw_spec)


def test_post_filter_rejected(raw_spec) -> None:
    raw_spec["access_control"]["filter_injection"] = "post_filter"
    with pytest.raises(ValidationError, match="pre_filter"):
        TaskSpec.model_validate(raw_spec)


def test_kb_ids_exceed_max(raw_spec) -> None:
    raw_spec["corpus_scope"]["kb_ids"] = [f"kb_{i}" for i in range(9)]
    with pytest.raises(ValidationError):
        TaskSpec.model_validate(raw_spec)


def test_kb_id_pattern_invalid(raw_spec) -> None:
    raw_spec["corpus_scope"]["kb_ids"] = ["course_rag"]
    with pytest.raises(ValidationError, match="kb_id"):
        TaskSpec.model_validate(raw_spec)


def test_doc_types_duplicate(raw_spec) -> None:
    raw_spec["doc_types"] = ["pdf", "pdf"]
    with pytest.raises(ValidationError, match="重复"):
        TaskSpec.model_validate(raw_spec)


def test_top_k_order_violation(raw_spec) -> None:
    raw_spec["retriever"]["top_k"]["fused"] = 5
    with pytest.raises(ValidationError, match="top_k"):
        TaskSpec.model_validate(raw_spec)


def test_embedding_dim_fixed(raw_spec) -> None:
    raw_spec["embedding_model"]["dense"]["dim"] = 768
    with pytest.raises(ValidationError, match="1024"):
        TaskSpec.model_validate(raw_spec)


def test_time_range_requires_two_dates(raw_spec) -> None:
    raw_spec["retriever"]["filters"]["time_range"] = ["2026-01-01"]
    with pytest.raises(ValidationError, match="time_range"):
        TaskSpec.model_validate(raw_spec)


def test_time_range_reversed(raw_spec) -> None:
    raw_spec["retriever"]["filters"]["time_range"] = ["2026-12-31", "2026-01-01"]
    with pytest.raises(ValidationError, match="time_range"):
        TaskSpec.model_validate(raw_spec)


def test_citation_forces_stream(raw_spec) -> None:
    raw_spec["citation_required"] = "paragraph"
    raw_spec["generator"]["stream"] = False
    spec = TaskSpec.model_validate(raw_spec)
    assert spec.generator.stream is True


def test_hybrid_all_zero_weights_rejected(raw_spec) -> None:
    raw_spec["retriever"]["weights"] = {"dense": 0, "sparse": 0, "bm25": 0}
    with pytest.raises(ValidationError, match="权重"):
        TaskSpec.model_validate(raw_spec)


def test_dump_roundtrip(raw_spec) -> None:
    spec = TaskSpec.model_validate(raw_spec)
    assert TaskSpec.model_validate(spec.dump()).task_id == spec.task_id


def test_score_threshold_is_empty_recall_guard_only() -> None:
    """score_threshold 只做空召回保护，不得回退到 0.35 这类可答性阈值。

    实测（scripts/calibrate_v3.py，12 份跨文体语料、70 条域内 + 26 条域外）：
    域内 top1 最低 0.069，共享实体的难负例最高 0.926，两者完全重叠。
    阈值提到 0.30 时域内误拒 9/70，难负例仍有 4/20 放行——抬高阈值只会
    损失可答问题的召回，换不来对不可答问题的拦截。可答性判定在生成层。
    """
    from app.schemas.task_spec import Reranker

    assert Reranker().score_threshold <= 0.02
    assert Reranker().coverage_threshold == 0.5


def test_eval_script_reads_coverage_threshold_from_config() -> None:
    """评测脚本不得把覆盖率判定线写死。

    曾经写死 0.55，配置改成 0.5 后脚本判定与线上口径不一致，
    评测结论与真实行为脱节。
    """
    source = (BASE_DIR / "scripts" / "eval_qa.py").read_text(encoding="utf-8")
    assert "coverage_threshold" in source
    assert 'coverage"] >= 0.55' not in source


def test_shipped_spec_threshold_matches_schema_default() -> None:
    spec = TaskSpec.load(BASE_DIR / "config" / "task_spec.yaml")
    assert spec.reranker.score_threshold <= 0.02
