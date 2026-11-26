"""表格指标：结构相似度 + 单元格内容准确率。

**关于 TEDS**：官方 TEDS 基于表格的树结构做树编辑距离，需要完整的 HTML 树。
本项目产出的是 rows/cells 网格，没有可靠的单元格父子树，因此这里实现"等效结构相似度"：

    score = 0.3 * 行数相似 + 0.3 * 列数相似 + 0.4 * 单元格内容匹配率

报告里必须写成 `structure_similarity`（等效指标），**不得声称是官方 TEDS**。
"""

from __future__ import annotations

import re

Rows = list[list[str]]


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def _shape_score(pred_rows: int, gold_rows: int) -> float:
    if gold_rows == 0:
        return 1.0 if pred_rows == 0 else 0.0
    return max(0.0, 1 - abs(pred_rows - gold_rows) / gold_rows)


def _col_score(pred: Rows, gold: Rows) -> float:
    pairs = min(len(pred), len(gold))
    if pairs == 0:
        return 0.0
    scores: list[float] = []
    for index in range(pairs):
        gold_cols = len(gold[index])
        pred_cols = len(pred[index])
        if gold_cols == 0:
            scores.append(1.0 if pred_cols == 0 else 0.0)
        else:
            scores.append(max(0.0, 1 - abs(pred_cols - gold_cols) / gold_cols))
    return sum(scores) / pairs


def cell_content_accuracy(pred: Rows, gold: Rows) -> float:
    """按 (行,列) 对齐后，单元格文本完全一致的占比（忽略空白）。"""
    total = 0
    matched = 0
    for row_index, gold_row in enumerate(gold):
        for col_index, gold_value in enumerate(gold_row):
            total += 1
            if row_index >= len(pred) or col_index >= len(pred[row_index]):
                continue
            if _norm(pred[row_index][col_index]) == _norm(gold_value):
                matched += 1
    if total == 0:
        return 1.0 if not pred else 0.0
    return matched / total


def structure_similarity(pred: Rows, gold: Rows) -> float:
    """等效结构相似度（见模块注释，不是官方 TEDS）。"""
    if not gold and not pred:
        return 1.0
    score = (
        0.3 * _shape_score(len(pred), len(gold))
        + 0.3 * _col_score(pred, gold)
        + 0.4 * cell_content_accuracy(pred, gold)
    )
    return round(min(max(score, 0.0), 1.0), 4)


# ---------- P2 新增：跨页表格连续性 ----------


def cross_page_continuity(
    pred_row_groups: list[list[str]], gold_rows: list[str]
) -> float:
    """跨页表格连续性：拆成多段（可能跨页）的行，按顺序拼接后与 gold 行序一致的比例。

    - `pred_row_groups`：解析产出的各段表格的行文本列表（每行一个规范化字符串）；
    - `gold_rows`：人工标注的完整行序列（同样规范化字符串）。

    连续性 = 拼接序列与 gold 序列的最长公共子序列长度 / gold 行数。
    乱序、丢行、重复都会降低分值。无 gold 行返回 1.0（无可断言内容）。
    """
    import difflib

    gold_norm = [str(row).strip() for row in gold_rows if str(row).strip()]
    if not gold_norm:
        return 1.0 if not pred_row_groups else 0.0

    flat: list[str] = []
    for group in pred_row_groups:
        for row in group:
            text = str(row).strip()
            if text:
                flat.append(text)

    if not flat:
        return 0.0
    matcher = difflib.SequenceMatcher(a=gold_norm, b=flat)
    matched = sum(block.size for block in matcher.get_matching_blocks())
    return min(matched / len(gold_norm), 1.0)
