"""阈值调参与 RAGAS 封装单元测试。"""

from __future__ import annotations

import dataclasses

import pytest
from app.services.eval.tune import (
    COVERAGE_MIN,
    SCORE_MAX,
    SCORE_MIN,
    ThresholdPatch,
    tune_thresholds,
)


def test_tune_scores_half_of_floor() -> None:
    patch = tune_thresholds(0.02, 0.5, [0.069, 0.5, 0.9], [1.0, 1.0, 1.0])
    # 域内最低 0.069，除以 2 = 0.0345
    assert patch.score_threshold == 0.0345
    assert patch.changed is True


def test_tune_score_clamped_to_min() -> None:
    # 域内最低分极低（0.005），除以 2 低于 SCORE_MIN，被钳到 0.01
    patch = tune_thresholds(0.02, 0.5, [0.005], [1.0])
    assert patch.score_threshold == SCORE_MIN


def test_tune_score_clamped_to_max() -> None:
    # 域内最低分很高（0.5），除以 2 仍高于 SCORE_MAX，被钳到 0.10
    patch = tune_thresholds(0.02, 0.5, [0.5], [1.0])
    assert patch.score_threshold == SCORE_MAX


def test_tune_coverage_floors_at_min() -> None:
    patch = tune_thresholds(0.02, 0.5, [0.1], [0.2, 0.3])
    # 最低覆盖 0.2，-0.05 = 0.15，但不得低于 0.5
    assert patch.coverage_threshold == COVERAGE_MIN


def test_tune_coverage_lowers_to_low_minus_margin() -> None:
    patch = tune_thresholds(0.02, 0.5, [0.1], [0.9, 0.95])
    # 最低覆盖 0.9，-0.05 = 0.85
    assert patch.coverage_threshold == 0.85


def test_tune_no_change_when_empty_and_same() -> None:
    patch = tune_thresholds(0.02, 0.5, [], [])
    assert patch.changed is False
    assert patch.score_threshold == 0.02
    assert patch.coverage_threshold == 0.5


def test_tune_unchanged_when_already_target() -> None:
    # 域内最低 0.069 → /2 = 0.0345 已是当前值；coverage 空列表不触发调整
    patch = tune_thresholds(0.0345, 0.5, [0.069], [])
    assert patch.changed is False
    assert patch.score_threshold == 0.0345
    assert patch.coverage_threshold == 0.5


def test_threshold_patch_is_frozen() -> None:
    patch = ThresholdPatch(score_threshold=0.03, coverage_threshold=0.5)
    with pytest.raises(dataclasses.FrozenInstanceError):
        patch.score_threshold = 0.5  # type: ignore[misc]
