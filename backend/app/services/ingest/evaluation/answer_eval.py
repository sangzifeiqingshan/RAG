"""RAG 3.0 P2：证据可靠性与引用一致性评估。

三个能力（全部可注入 llm，测试用替身）：
1. `classify_answerability(result)`：检索层的可回答性分类
   （no_evidence / weak_evidence / ok）；
2. `evidence_quality(result)`：证据质量评分（相关性 / 多样性 / 数量）；
3. `citation_support(answer, citations, llm=None)`：**逐条引用验证**
   ——"引用是否真正支持它所附着的句子"，不只验证引用存在。

所有 LLM 调用失败返回 None（NO_DATA），绝不编造。
"""

from __future__ import annotations

import re

from app.services.generate.citation import CitationReport, resolve_citations
from app.services.retrieve.pipeline import RetrievalResult

# rerank_top1 低于该值视为弱证据（与拒答阈值 0.02 区分：弱≠拒答，但需提示）
WEAK_EVIDENCE_TOP1 = 0.15
WEAK_EVIDENCE_COUNT = 2

_SENTENCE_SPLIT = re.compile(r"(?<=[。！？.!?])\s*")
_CITE_MARK = re.compile(r"\[\[(\d+)\]\]")


def classify_answerability(result: RetrievalResult) -> str:
    """检索层可回答性分类（规则，可解释）。

    - `no_evidence`：拒答（空召回或 rerank 全员低于阈值）；
    - `weak_evidence`：有上下文但数量少或 top1 分数低；
    - `ok`：证据充分。

    冲突/版本过期/权限不可见需要语料级信息或人工标注，检索层不判
    （权限不可见已在评测场景里验证为正确拒答）。
    """
    if result.refused or not result.contexts:
        return "no_evidence"
    if len(result.contexts) < WEAK_EVIDENCE_COUNT or result.rerank_top1 < WEAK_EVIDENCE_TOP1:
        return "weak_evidence"
    return "ok"


def evidence_quality(result: RetrievalResult) -> dict:
    """证据质量评分（规则，无 LLM）。

    - relevance：rerank 平均分（rerank 模型对 query-text 的相关度）；
    - max_relevance：top1 分数；
    - diversity：去重后比例（1 = 无重复证据）；
    - count：证据条数。
    """
    contexts = result.contexts
    if not contexts:
        return {"relevance": None, "max_relevance": None, "diversity": None, "count": 0}

    scores = [context.score for context in contexts if context.score is not None]
    unique_texts = {"".join(text.split()) for text in (context.text for context in contexts)}
    return {
        "relevance": round(sum(scores) / len(scores), 4) if scores else None,
        "max_relevance": round(max(scores), 4) if scores else None,
        "diversity": round(len(unique_texts) / len(contexts), 4),
        "count": len(contexts),
    }


def _cited_sentences(answer: str) -> list[tuple[int, str]]:
    """把回答按句拆开，返回 (引用编号, 陈述句) 列表。"""
    claims: list[tuple[int, str]] = []
    for sentence in _SENTENCE_SPLIT.split(answer):
        for match in _CITE_MARK.finditer(sentence):
            index = int(match.group(1))
            claim = _CITE_MARK.sub("", sentence).strip()
            if claim:
                claims.append((index, claim))
    return claims


_SUPPORT_PROMPT = """你是严格的评测裁判。判断【证据】是否支持【陈述】。
只输出一行 JSON：{"supported": true/false, "reason": "简短理由"}
注意：证据必须包含陈述中的关键事实（数值/实体/结论），措辞不同不算不支持。"""


def _complete(prompt: str) -> str:
    from app.services.generate.llm import complete

    return complete(
        [{"role": "user", "content": prompt}],
        temperature=0.0,
        max_tokens=128,
    )


def citation_support(
    answer: str,
    contexts: list,
    *,
    llm=None,
    report: CitationReport | None = None,
) -> dict | None:
    """逐条验证"引用是否支持它所附着的句子"。

    - 结构校验（无 LLM）：引用编号必须能在上下文中解析出 quote；
    - 语义校验（LLM）：证据 quote 是否支持对应陈述。

    返回 {"support_rate", "checked", "unsupported": [(index, claim, reason)...]}；
    没有引用或全部校验失败返回 None。
    """
    if not answer.strip():
        return None
    resolved = report or resolve_citations(answer, contexts)
    quote_by_index = {item.index: item.quote for item in resolved.citations}
    claims = _cited_sentences(answer)
    if not claims:
        return None

    verified = 0
    supported = 0
    unsupported: list[dict] = []
    for index, claim in claims:
        quote = quote_by_index.get(index)
        if not quote:
            # 引用编号越界：结构问题直接记 unsupported（无需 LLM）
            unsupported.append({"index": index, "claim": claim[:80], "reason": "引用编号不存在"})
            continue
        prompt = f"{_SUPPORT_PROMPT}\n\n【陈述】{claim}\n【证据】{quote[:300]}"
        try:
            raw = (llm or _complete)(prompt)
        except Exception:  # noqa: BLE001 - 限流/超时：该条不计入
            continue
        match = re.search(r"\{[^{}]*\}", raw, re.DOTALL)
        if not match:
            continue
        import json as _json

        try:
            data = _json.loads(match.group(0))
        except Exception:  # noqa: BLE001
            continue
        verified += 1
        if bool(data.get("supported")):
            supported += 1
        else:
            unsupported.append(
                {"index": index, "claim": claim[:80], "reason": str(data.get("reason", ""))[:100]}
            )

    if verified == 0 and not unsupported:
        return None
    return {
        "support_rate": round(supported / verified, 4) if verified else None,
        "checked": verified,
        "unsupported": unsupported,
    }
