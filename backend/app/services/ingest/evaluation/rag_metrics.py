"""RAG 效果指标（P2b）：Recall@K / MRR / 命中判断。

输入统一为"召回的文本列表 + 期望命中的原文片段"：
- 命中 = 规范化后的 expected 文本出现在某条召回文本里；
- 这些指标只依赖检索结果，不依赖 LLM——合成样本即可真跑。
"""

from __future__ import annotations

import re


def _norm(text: str) -> str:
    """只保留字母/数字/中文：消除表格行分隔符（| 、 ，）与空白的口径差异。"""
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", str(text or "").lower())


def is_hit(retrieved_texts: list[str], expected: str | list[str]) -> bool:
    """命中判断。

    - expected 为字符串：规范化后是某条召回文本的子串；
    - expected 为列表（表格单元格等）：所有词元都出现在召回文本的并集里
      （顺序无关——V2 的表格行渲染是"列名，值"交错格式，与 legacy 的
      "a | b | c" 口径不同，按子串匹配会误判）。
    """
    union = _norm(" ".join(retrieved_texts))
    if isinstance(expected, list):
        tokens = [token for token in (_norm(item) for item in expected) if token]
        return bool(tokens) and all(token in union for token in tokens)
    expected_norm = _norm(expected)
    if not expected_norm:
        return False
    return expected_norm in union


def recall_at_k(retrieved_texts: list[str], expected: str | list[str], k: int = 5) -> int:
    """0/1：前 K 条里是否命中期望内容。"""
    return int(is_hit(retrieved_texts[:k], expected))


def mrr(retrieved_texts: list[str], expected: str | list[str], k: int = 10) -> float:
    """期望内容首次出现的倒数排名；未命中为 0。列表形式取"全部词元出现"的首位。"""
    expected_norm = _norm(expected) if isinstance(expected, str) else None
    if isinstance(expected, list):
        tokens = [token for token in (_norm(item) for item in expected) if token]
        if not tokens:
            return 0.0
        for rank, text in enumerate(retrieved_texts[:k], start=1):
            if all(token in _norm(text) for token in tokens):
                return 1.0 / rank
        # 词元分散在多条召回里也算命中（最低排名 = k+1 之后，按 0 处理过严）
        # 保持保守：跨条命中记 0.5
        union = _norm(" ".join(retrieved_texts[:k]))
        if all(token in union for token in tokens):
            return 0.5
        return 0.0
    if not expected_norm:
        return 0.0
    for rank, text in enumerate(retrieved_texts[:k], start=1):
        if expected_norm in _norm(text):
            return 1.0 / rank
    return 0.0


def summarize_rag(rows: list[dict]) -> dict:
    """聚合逐样本结果：均值 + 未执行标记。

    rows 元素：{"recall_at_5": int|None, "mrr": float|None, ...}
    """
    summary: dict[str, float | str] = {}
    for key in ("recall_at_5", "recall_at_10", "mrr", "ingest_ms", "retrieval_ms"):
        values = [row[key] for row in rows if isinstance(row.get(key), (int, float))]
        summary[key] = round(sum(values) / len(values), 4) if values else "NO_DATA"
    summary["samples"] = len(rows)
    summary["hits"] = sum(int(row.get("recall_at_5") or 0) for row in rows)
    return summary
