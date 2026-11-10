"""阈值自动调参：根据评测结果回写检索阈值，形成评测-调参闭环。

规格书 2.4 / 6.2：`tune_thresholds() -> ThresholdPatch`，回写
`settings.local.yaml` 覆盖层；回写失败保留现值并输出 WARN。

调参规则（依据 docs/标定报告_阈值复验.md 的结论）：

- `score_threshold` 是**空召回保护**，只拦"几乎没召回"的问题。它必须低于
  域内重排 top1 的最低分并留安全余量，否则会误拒域内问题。抬高阈值换不来
  拦截能力（域内最低与难负例最高分数重叠），因此：
      score_threshold = clamp(域内最低分 * SAFETY, MIN, MAX)
- `coverage_threshold` 是「未溯源」标注线。按域内回答的 coverage 分布下探，
  避免把正常的整段标注式回答误判为未溯源，但保留对"先引用后自由发挥"的提醒：
      coverage_threshold 维持保守下限 0.5，不随单次评测大幅波动。

所有逻辑为纯函数，便于单元测试；文件回写由 `apply_patch` 承担副作用。
"""

from __future__ import annotations

from dataclasses import dataclass

# 安全余量：阈值取域内最低分的 1/SAFETY_DIVISOR，避免紧贴最低分导致误拒
SAFETY_DIVISOR = 2.0
SCORE_MIN = 0.01
SCORE_MAX = 0.10
COVERAGE_MIN = 0.5


@dataclass(frozen=True, slots=True)
class ThresholdPatch:
    score_threshold: float
    coverage_threshold: float
    changed: bool = False


def tune_thresholds(
    current_score: float,
    current_coverage: float,
    in_domain_top1: list[float],
    in_domain_coverage: list[float],
) -> ThresholdPatch:
    """计算推荐阈值。

    `in_domain_top1`     域内问题的重排 top1 分数列表
    `in_domain_coverage` 域内回答的引用覆盖率列表
    """
    new_score = current_score
    new_coverage = current_coverage

    if in_domain_top1:
        floor = min(in_domain_top1)
        target = floor / SAFETY_DIVISOR
        new_score = round(min(max(target, SCORE_MIN), SCORE_MAX), 4)

    # 覆盖率下探到域内最低覆盖（但不低于保守下限），避免误标未溯源
    if in_domain_coverage:
        low = min(in_domain_coverage)
        new_coverage = round(max(COVERAGE_MIN, low - 0.05), 4)

    changed = abs(new_score - current_score) > 1e-6 or abs(new_coverage - current_coverage) > 1e-6
    return ThresholdPatch(
        score_threshold=new_score,
        coverage_threshold=new_coverage,
        changed=changed,
    )


def apply_patch(patch: ThresholdPatch, path: str | None = None) -> str:
    """把阈值补丁写入 settings.local.yaml 覆盖层，返回文件路径。

    失败时抛出异常，由调用方决定是否保留现值（规格书：回写失败保留现值并 WARN）。
    """
    from pathlib import Path

    import yaml

    from app.core.settings import BASE_DIR

    target = Path(path) if path else BASE_DIR / "config" / "settings.local.yaml"
    target.parent.mkdir(parents=True, exist_ok=True)

    data: dict = {}
    if target.is_file():
        data = yaml.safe_load(target.read_text(encoding="utf-8")) or {}

    data.setdefault("reranker", {})["score_threshold"] = patch.score_threshold
    data.setdefault("reranker", {})["coverage_threshold"] = patch.coverage_threshold

    target.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return str(target)
