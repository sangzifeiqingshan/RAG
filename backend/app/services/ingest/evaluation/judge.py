"""RAG 3.0 P0-4：LLM 裁判（Answer Correctness / Faithfulness）。

- temperature=0，每样本 1 次调用，429 重试复用 `llm.complete`；
- 输出解析失败/异常返回 None（报告显示 NO_DATA），绝不编造分数；
- llm 可注入（测试用替身）。
"""

from __future__ import annotations

import json
import re

_CORRECTNESS_PROMPT = """你是严格的评测裁判。给定【问题】【标准答案】【系统回答】，
判断系统回答与标准答案在**事实层面**是否一致（数值、实体、结论必须一致；措辞可以不同）。
只输出一行 JSON：{"score": 0到1之间的小数, "reason": "简短理由"}
score：1.0 完全一致；0.5 部分一致/含糊；0.0 矛盾或答非所问。"""

_FAITHFULNESS_PROMPT = """你是严格的评测裁判。给定【系统回答】和它引用的【证据列表】，
判断回答中的每个事实性陈述是否都有证据支持（不允许编造）。
只输出一行 JSON：{"score": 0到1之间的小数, "reason": "简短理由"}
score：1.0 全部有据；0.5 部分无据；0.0 主要内容无据。"""


def _parse_json(raw: str) -> dict | None:
    """从 LLM 输出中稳健地解析 {"score": x, "reason": y}。"""
    match = re.search(r"\{[^{}]*\}", raw, re.DOTALL)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except Exception:  # noqa: BLE001
        return None
    score = data.get("score")
    if not isinstance(score, (int, float)) or not 0 <= float(score) <= 1:
        return None
    return {"score": round(float(score), 4), "reason": str(data.get("reason", ""))[:200]}


def _complete(prompt: str) -> str:
    from app.services.generate.llm import complete

    return complete(
        [{"role": "user", "content": prompt}],
        temperature=0.0,
        max_tokens=256,
    )


def judge_answer(
    question: str, expected_answer: str, answer: str, *, llm=None
) -> dict | None:
    """Answer Correctness：系统回答 vs 标准答案。失败返回 None。"""
    if not answer.strip():
        return None
    prompt = (
        f"{_CORRECTNESS_PROMPT}\n\n【问题】{question}\n"
        f"【标准答案】{expected_answer or '（无标准答案）'}\n【系统回答】{answer}"
    )
    try:
        raw = (llm or _complete)(prompt)
    except Exception:  # noqa: BLE001 - 限流/超时：如实缺数
        return None
    return _parse_json(raw)


def judge_faithfulness(answer: str, evidence_texts: list[str], *, llm=None) -> dict | None:
    """Faithfulness：回答是否被证据支持。无证据或回答为空返回 None。"""
    if not answer.strip() or not evidence_texts:
        return None
    evidence_block = "\n".join(f"[{index}] {text[:300]}" for index, text in enumerate(evidence_texts, 1))
    prompt = f"{_FAITHFULNESS_PROMPT}\n\n【系统回答】{answer}\n【证据列表】\n{evidence_block}"
    try:
        raw = (llm or _complete)(prompt)
    except Exception:  # noqa: BLE001
        return None
    return _parse_json(raw)
