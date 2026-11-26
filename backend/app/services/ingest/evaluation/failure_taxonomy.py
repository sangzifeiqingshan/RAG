"""RAG 3.0 P4-2：失败分类（可解释的规则映射）。

`classify_failure(row)` 把一条评测/线上记录映射到失败类型：

| 类型 | 判定 |
|---|---|
| `none` | 无失败（正确回答或正确的拒答） |
| `recall_miss` | 可答问题，检索未命中（hit_rate=0）或被拒答 |
| `rerank` | 检索命中了（hit_rate=1）但 top-K 上下文里没有证据 → 排序把证据挤出 |
| `insufficient_context` | 证据在但相关分低（weak_evidence）→ 上下文不足 |
| `generation` | 证据充足但 judge 判回答错误 |
| `citation` | 回答正确但有引用不被证据支持 |
| `version` | expected_version 校验失败 |
| `permission` | 权限场景错误放行 |

判定顺序按"最上游优先"：先检索、再排序、再上下文、再生成、再引用。
"""

from __future__ import annotations

FAILURE_TYPES = (
    "none",
    "recall_miss",
    "rerank",
    "insufficient_context",
    "generation",
    "citation",
    "version",
    "permission",
)


def classify_failure(row: dict) -> str:
    answerable = bool(row.get("answerable"))
    refused = bool(row.get("refused"))
    hit_rate = row.get("hit_rate")
    answerability = row.get("answerability", "")
    correct = row.get("judge_correctness")
    citation_support = row.get("citation_support")

    # 1) 不可答问题：正确拒答 = 无失败；错误放行 = permission/version 类
    if not answerable:
        if row.get("expected_version_ok") is False:
            return "version"
        if refused:
            return "none"
        return "permission"

    # 2) 可答问题：拒答 = 检索遗漏
    if refused or answerability == "no_evidence":
        return "recall_miss"

    # 3) 版本校验失败优先于其它（答案基于过期版本）
    if row.get("expected_version_ok") is False:
        return "version"

    # 4) 检索未命中
    if hit_rate == 0 or (hit_rate is None and row.get("recall_at_5") == 0):
        return "recall_miss"

    # 4.5) 召回池里有证据但被挤出 top-K → rerank 排序问题
    if row.get("recall_at_5") == 0 and hit_rate == 1:
        return "rerank"

    # 4.5) 召回池里有证据但被挤出 top-K → rerank 排序问题
    if row.get("recall_at_5") == 0 and hit_rate == 1:
        return "rerank"

    # 5) 命中了但证据被挤出 top-K（weak_evidence + judge 低分）
    if answerability == "weak_evidence" and isinstance(correct, dict) and correct["score"] < 0.5:
        return "insufficient_context"

    # 6) 证据充足但回答错误 → 生成
    if isinstance(correct, dict) and correct["score"] < 0.5:
        return "generation"

    # 7) 回答正确但有引用不被支持 → 引用错误
    if isinstance(citation_support, dict) and citation_support["support_rate"] is not None:
        if citation_support["support_rate"] < 1.0:
            return "citation"

    return "none"


def summarize_failures(rows: list[dict]) -> dict:
    counts: dict[str, int] = {name: 0 for name in FAILURE_TYPES}
    for row in rows:
        counts[classify_failure(row)] += 1
    return dict(sorted(counts.items(), key=lambda item: -item[1]))
