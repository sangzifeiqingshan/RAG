"""RAG 3.0 P3：检索路由规则（可解释、可测试，不引入 LLM 决策）。

`plan_strategy(query)` 返回检索策略建议：
- 多跳：问题包含对比/比较/差值意图（需要两个事实再计算）；
- 表格优先：金额/数量/预算类精确查询 → BM25 优先 + Dense 补充（P1 消融：
  BM25 是表格数值查询的关键通道）；
- 普通：其余问题走默认三路。

路由只返回**建议参数**（channels/strategy），由调用方决定是否采用；
生产默认不接线，避免未经验证的路由改变线上行为。
"""

from __future__ import annotations

_MULTI_HOP_HINTS = [
    "对比", "比较", "哪个更", "差多少", "变化",
    "compare", "which is higher", "which is lower", "difference", "vs",
    "higher", "lower", "更高", "更低",
]
_TABLE_HINTS = [
    "金额", "预算", "费用", "标准", "上限", "多少元", "数量",
    "allowance", "budget", "amount", "price", "cost", "fee",
]


def plan_strategy(query: str) -> dict:
    text = query.strip().lower()
    if not text:
        return {"strategy": "normal", "channels": None, "reason": "空查询"}

    if any(hint in text for hint in _MULTI_HOP_HINTS):
        return {
            "strategy": "multi_hop",
            "channels": None,  # 三路（P1：G 配置最优）
            "reason": "检测到对比/差值意图，需要多事实检索",
        }

    if any(hint in text for hint in _TABLE_HINTS):
        return {
            "strategy": "table_first",
            "channels": ["bm25", "dense"],  # P1：BM25 是数值查询关键通道
            "reason": "检测到金额/数量类精确查询",
        }

    return {"strategy": "normal", "channels": None, "reason": "默认三路"}
