"""文本级指标：CER / WER / 阅读顺序准确率。

都是纯函数，输入输出都是数字，便于做回归对比。
"""

from __future__ import annotations

import difflib
import re


def levenshtein(a: str, b: str) -> int:
    """编辑距离（空间优化到 O(min(n,m))）。"""
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    if len(a) < len(b):
        a, b = b, a
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        current = [i]
        for j, cb in enumerate(b, start=1):
            insert = current[j - 1] + 1
            delete = previous[j] + 1
            substitute = previous[j - 1] + (ca != cb)
            current.append(min(insert, delete, substitute))
        previous = current
    return previous[-1]


def _normalize(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


def cer(predicted: str, gold: str) -> float:
    """字符错误率 = 编辑距离 / 参考长度。gold 为空时：pred 为空记 0，否则 1。"""
    target = _normalize(gold)
    if not target:
        return 0.0 if not _normalize(predicted) else 1.0
    return min(levenshtein(_normalize(predicted), target) / len(target), 1.0)


def wer(predicted: str, gold: str) -> float:
    """词错误率（按空白切词；中文不分词时请用 CER）。"""
    pred_words = (predicted or "").split()
    gold_words = (gold or "").split()
    if not gold_words:
        return 0.0 if not pred_words else 1.0
    matches = sum(
        block.size
        for block in difflib.SequenceMatcher(a=gold_words, b=pred_words).get_matching_blocks()
    )
    return min(1 - matches / len(gold_words), 1.0)


def block_type_accuracy(pred_types: list[str], gold_types: list[str]) -> float:
    """块类型序列的匹配率（用序列对齐，容忍漏块/多块）。"""
    if not gold_types:
        return 0.0 if pred_types else 1.0
    matcher = difflib.SequenceMatcher(a=gold_types, b=pred_types)
    matched = sum(block.size for block in matcher.get_matching_blocks())
    return matched / len(gold_types)


def reading_order_accuracy(gold_texts: list[str], pred_texts: list[str]) -> float:
    """阅读顺序正确率。

    做法：把每个 gold 块文本定位到 pred 序列中的下标（精确匹配优先，退化到包含匹配），
    然后统计"gold 中相邻且都能定位"的块，在 pred 里是否也保持递增顺序。
    """
    if len(gold_texts) < 2:
        return 1.0 if gold_texts else 0.0

    normalized_pred = [_normalize(text) for text in pred_texts]
    positions: list[int] = []
    for text in gold_texts:
        key = _normalize(text)
        if not key:
            continue
        index = next((i for i, value in enumerate(normalized_pred) if value == key), None)
        if index is None:
            index = next((i for i, value in enumerate(normalized_pred) if key in value), None)
        if index is not None:
            positions.append(index)

    if len(positions) < 2:
        return 0.0
    ordered_pairs = sum(1 for i in range(len(positions) - 1) if positions[i] < positions[i + 1])
    return ordered_pairs / (len(positions) - 1)


# ---------- P2 新增：完整率 / 重复率 / 标题层级 ----------


def text_completeness(gold_lines: list[str], pred_text: str) -> float:
    """文本完整率：gold 的行（规范化后）有多少出现在 pred 里。

    行级包含判断而非全文比对——版式变化（换行合并、空格差异）不应扣分。
    空 gold 返回 1.0（没有可丢的内容）；pred 为空返回 0.0。
    """
    if not gold_lines:
        return 1.0
    pred_norm = _normalize(pred_text)
    if not pred_norm:
        return 0.0
    found = sum(1 for line in gold_lines if _normalize(line) and _normalize(line) in pred_norm)
    return found / len([line for line in gold_lines if _normalize(line)])


def duplicate_rate(text: str, *, shingle: int = 8) -> float:
    """重复率：长度为 shingle 的滑窗中，重复出现（第二次起）的占比。

    用于发现"页眉页脚/水印没有去干净"或"段落被重复切块"。
    文本短于 shingle 时返回 0.0。
    """
    clean = _normalize(text)
    if len(clean) < shingle:
        return 0.0
    grams = [clean[i : i + shingle] for i in range(len(clean) - shingle + 1)]
    seen: set[str] = set()
    duplicated = 0
    for gram in grams:
        if gram in seen:
            duplicated += 1
        else:
            seen.add(gram)
    return duplicated / len(grams) if grams else 0.0


def heading_level_accuracy(
    pred_titles: list[tuple[str, int | None]], gold_titles: list[tuple[str, int]]
) -> float:
    """标题层级准确率：gold 标题按文本匹配到 pred 后，级别一致的比例。

    pred 元素为 (text, level|None)。未匹配到 pred 的 gold 标题计为错误。
    """
    if not gold_titles:
        return 1.0 if not pred_titles else 0.0
    pred_map: dict[str, int | None] = {}
    for text, level in pred_titles:
        key = _normalize(text)
        if key and key not in pred_map:
            pred_map[key] = level
    correct = 0
    total = 0
    for text, level in gold_titles:
        key = _normalize(text)
        if not key:
            continue
        total += 1
        if pred_map.get(key) == level:
            correct += 1
    return correct / total if total else 0.0
