"""版本与激活策略（B8）：影子写入 → 校验 → 切换。

目的：任何一次重解析都不能让用户在"新旧之间"搜到半成品。
规则：
1. 新版本号 = 当前版本 + 1（无版本时从 1 开始）；
2. 新版本写入后必须通过校验（chunk 数 == 向量数 + 抽样回查成功）才允许激活；
3. 校验失败保留旧版本，新版本标 invalid，不删除任何旧数据；
4. 旧版本由后台延迟清理（保留 N 天），不在本模块内做删除。
"""

from __future__ import annotations

from dataclasses import dataclass, field


def next_version(current: int | None) -> int:
    """当前版本 -> 新版本号。无版本（None/0/负数）视为 1。"""
    if current is None or current < 1:
        return 1
    return current + 1


@dataclass(slots=True)
class ActivationCheck:
    ok: bool
    reasons: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"ok": self.ok, "reasons": list(self.reasons)}


def check_activation(
    *,
    expected_chunks: int,
    actual_vectors: int,
    sample_hit: bool = True,
    min_sample_hits: int = 1,
    sample_checked: int = 1,
) -> ActivationCheck:
    """激活前校验。

    - expected_chunks：本次应写入的 chunk 数（业务侧统计）
    - actual_vectors：Milvus 中该 doc + version 的实际条数
    - sample_hit / sample_checked：抽样回查是否命中（dense 查询能否召回自己）
    """
    reasons: list[str] = []
    if expected_chunks <= 0:
        reasons.append("没有可写入的 chunk")
    if actual_vectors != expected_chunks:
        reasons.append(f"向量数不匹配：预期 {expected_chunks}，实际 {actual_vectors}")
    if not sample_hit:
        reasons.append("抽样回查失败（向量写入了但召回不到）")
    if sample_checked < min_sample_hits:
        reasons.append("抽样数量不足，无法确认可召回")
    return ActivationCheck(ok=not reasons, reasons=reasons)


@dataclass(slots=True)
class ShadowPlan:
    doc_id: str
    from_version: int | None
    to_version: int
    keep_old: bool = True
    note: str = ""


def plan_shadow(doc_id: str, current_version: int | None, *, keep_old: bool = True) -> ShadowPlan:
    """生成一次影子写入计划（不执行任何 IO）。"""
    target = next_version(current_version)
    note = (
        f"写入 version={target}，校验通过后切换 active_version；"
        f"{'旧版本保留待延迟清理' if keep_old else '旧版本立即失效（不推荐）'}"
    )
    return ShadowPlan(
        doc_id=doc_id, from_version=current_version, to_version=target, keep_old=keep_old, note=note
    )
