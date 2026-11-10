"""多跳二次检索判定。

规格书 2.3：首轮检索结果暗示答案需要跨文档/跨段落补全时，生成 0–2 条
子查询进行二次检索；二次检索全空则终止多跳，回退首轮结果。

判定成本必须被正视：这是一次**非流式**大模型调用，发生在首字之前，
实测 qwen-max 0.7–2.9s，用户全程白屏。所以这里设两道闸——
① 规则闸：短且无并列/比较词的问题视为单意图，不调模型；
② 模型闸：真正需要判断时用快模型（qwen-turbo），判定质量无损。
"""

from __future__ import annotations

import json
import re

from app.core.settings import get_settings
from app.services.retrieve.pipeline import Context

_HOP_PROMPT = (
    "你判断一个问题是否需要「二次检索」才能完整回答。"
    "如果答案可能依赖首轮证据之外的信息（例如需要关联另一份文档、"
    "补充某个子问题的细节），请给出 1 到 2 条用于二次检索的子查询，"
    '以 JSON 数组返回，如 ["子查询1", "子查询2"]。'
    "如果首轮证据已足够回答，返回空数组 []。只输出 JSON，不要解释。"
)

# 出现这些词说明问题里可能含多个意图/需要对照，值得交给模型判断
_COMPOUND_HINTS = (
    "和",
    "与",
    "以及",
    "分别",
    "对比",
    "比较",
    "区别",
    "差异",
    "除了",
    "同时",
    "还要",
    "另外",
    "哪个更",
)


def should_hop(query: str) -> bool:
    """规则闸：短且无并列/比较词的问题直接判定为单意图。

    实测这类问题的子查询几乎都是原问句的同义改写，二次检索召回的是
    近重复段落，进 prompt 后又被 token 预算截断，只换来延迟。
    """
    cfg = get_settings().spec.retriever.hop
    text = (query or "").strip()
    if not text:
        return False
    if len(text) >= cfg.min_chars:
        return True
    return any(hint in text for hint in _COMPOUND_HINTS)


def _parse_queries(raw: str) -> list[str]:
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.strip("`")
        raw = re.sub(r"^json\s*", "", raw, flags=re.IGNORECASE).strip()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if not isinstance(data, list):
        return []
    return [str(item).strip() for item in data if str(item).strip()][:2]


def plan_hop2(query: str, contexts: list[Context], llm=None) -> list[str]:
    """判定是否需要二次检索，返回 0–2 条子查询。"""
    cfg = get_settings().spec.retriever.hop
    if not cfg.enabled:
        return []
    if not query.strip() or not contexts:
        return []
    if not should_hop(query):
        return []

    if llm is None:
        try:
            from app.services.generate.llm import complete as _complete

            llm = _complete
        except Exception:  # noqa: BLE001
            llm = None

    if llm is None:
        return []

    preview = "\n".join(item.text[:200] for item in contexts[:3])
    try:
        raw = llm(
            [
                {"role": "system", "content": _HOP_PROMPT},
                {
                    "role": "user",
                    "content": f"【问题】{query}\n【首轮证据】\n{preview}",
                },
            ],
            temperature=0.0,
            max_tokens=cfg.max_tokens,
            model=cfg.model,
        )
        return _parse_queries(raw)
    except Exception:  # noqa: BLE001 - 判定失败降级为不多跳
        return []
