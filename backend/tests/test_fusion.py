"""RRF 融合单元测试。"""

from __future__ import annotations

import pytest
from app.services.retrieve.fusion import coverage, rrf_fuse


def test_single_list_keeps_order() -> None:
    fused = rrf_fuse({"dense": ["a", "b", "c"]}, k=60)
    assert [hit.chunk_id for hit in fused] == ["a", "b", "c"]
    assert fused[0].score > fused[1].score > fused[2].score


def test_agreement_across_lists_ranks_higher() -> None:
    fused = rrf_fuse(
        {"dense": ["a", "b"], "bm25": ["b", "a"]},
        k=60,
    )
    scores = {hit.chunk_id: hit.score for hit in fused}
    assert scores["a"] == pytest.approx(scores["b"])


def test_hit_in_both_lists_beats_single_list_hit() -> None:
    fused = rrf_fuse(
        {"dense": ["a", "c"], "sparse": ["a", "d"]},
        k=60,
    )
    assert fused[0].chunk_id == "a"
    assert len(fused[0].sources) == 2


def test_weight_zero_skips_source() -> None:
    fused = rrf_fuse(
        {"dense": ["a"], "bm25": ["b"]},
        weights={"dense": 1.0, "bm25": 0.0},
        k=60,
    )
    assert [hit.chunk_id for hit in fused] == ["a"]


def test_weight_scales_contribution() -> None:
    fused = rrf_fuse(
        {"dense": ["a"], "bm25": ["b"]},
        weights={"dense": 1.0, "bm25": 0.5},
        k=60,
    )
    scores = {hit.chunk_id: hit.score for hit in fused}
    assert scores["a"] > scores["b"]


def test_invalid_k_raises() -> None:
    with pytest.raises(ValueError, match="k"):
        rrf_fuse({"dense": ["a"]}, k=0)


def test_empty_input_returns_empty() -> None:
    assert rrf_fuse({}) == []


def test_coverage_counts_multi_source_hits() -> None:
    fused = rrf_fuse({"dense": ["a", "b"], "bm25": ["a", "c"]}, k=60)
    ratio = coverage(fused, hit_count=2)
    assert 0.0 < ratio <= 1.0
    assert coverage([], hit_count=2) == 0.0
