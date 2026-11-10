"""实体抽取与库内存在性校验。

规格书 2.3：从 query 抽取实体，校验其是否在知识库语料中出现；抽取异常时
跳过校验直接检索；全部实体均未命中时判定为「库内无该实体」，供上层拒答。

LLM 抽取为主（结构化输出），失败降级为规则抽取；库内命中校验走一次
轻量 BM25 关键词召回，不依赖额外模型。
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(slots=True)
class Entity:
    name: str
    hit: bool = False


# 规则抽取：引号、书名号、中文专有名词短语、连续字母数字
_QUOTED = re.compile(r"[\"'「『]([^\"'」』]{2,32})[\"'」』]")
_BOOK = re.compile(r"[《]([^》]{2,32})[》]")
_ALNUM = re.compile(r"[A-Za-z][A-Za-z0-9._-]{2,32}")

_ENTITY_PROMPT = (
    "从下面的问题中抽取关键实体（专有名词、产品名、术语、编号等），"
    '以 JSON 数组返回，每个元素形如 {"name": "实体名"}。'
    "不要抽取代词与虚词，最多返回 5 个实体。若没有明确实体，返回空数组 []。"
)


def extract_entities(query: str, llm=None) -> list[str]:
    """抽取实体名列表。`llm` 注入时优先走 LLM，否则/失败时降级规则抽取。

    `llm` 是接受 (messages, **kw) -> str 的可调用，缺省使用 `generate.llm.complete`。
    """
    text = query.strip()
    if not text:
        return []

    if llm is None:
        try:
            from app.services.generate.llm import complete as _complete

            llm = _complete
        except Exception:  # noqa: BLE001
            llm = None

    if llm is not None:
        try:
            raw = llm(
                [
                    {"role": "system", "content": _ENTITY_PROMPT},
                    {"role": "user", "content": text},
                ],
                temperature=0.0,
                max_tokens=128,
            )
            entities = _parse_llm_entities(raw)
            if entities:
                return entities
        except Exception:  # noqa: BLE001 - LLM 抽取失败降级规则
            pass

    return _rule_entities(text)


def _parse_llm_entities(raw: str) -> list[str]:
    """从 LLM 返回的 JSON（或纯文本）里解析实体名，容错处理。"""
    import json

    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.strip("`")
        raw = re.sub(r"^json\s*", "", raw, flags=re.IGNORECASE).strip()

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return []

    if isinstance(data, list):
        names = []
        for item in data:
            if isinstance(item, str):
                names.append(item)
            elif isinstance(item, dict) and item.get("name"):
                names.append(str(item["name"]))
        return _dedupe(names)
    return []


def _rule_entities(text: str) -> list[str]:
    names: list[str] = []
    for pattern in (_QUOTED, _BOOK):
        names.extend(match.group(1) for match in pattern.finditer(text))
    names.extend(match.group(0) for match in _ALNUM.finditer(text))
    return _dedupe(names)


def _dedupe(names: list[str]) -> list[str]:
    seen: list[str] = []
    for name in names:
        name = name.strip()
        if name and name not in seen:
            seen.append(name)
    return seen[:5]


def check_entities(entities: list[str], contexts_text: str) -> list[Entity]:
    """校验每个实体是否在检索上下文中出现（词面命中即可）。"""
    return [Entity(name=name, hit=name in contexts_text) for name in entities]


def all_miss(entities: list[Entity]) -> bool:
    """全部实体均未命中，且确有实体。"""
    return bool(entities) and all(not entity.hit for entity in entities)
