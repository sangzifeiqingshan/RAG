"""RAGAS 离线评测封装：faithfulness 与 context_recall 的 LLM 蕴含判定。

规格书 6.1 用 RAGAS 计算 `context_recall` 与 `faithfulness`，与规则版
`metrics.py` 互补：规则版可离线快速回归，RAGAS 版用 LLM 做语义蕴含判定，
更接近真实忠实度。二者都产出同名指标，`scripts/eval.py` 优先用 RAGAS，
失败或未配置时回退规则版。

RAGAS 需要 LLM：走 DashScope 的 OpenAI 兼容端点（qwen-max），与生成层
共用凭据。构造经 `llm_factory`，避免使用已废弃的 `LangchainLLMWrapper`。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True)
class RagasSample:
    user_input: str
    reference: str
    retrieved_contexts: list[str]
    response: str


def build_llm():  # noqa: ANN201
    """构造 RAGAS 使用的 LLM（DashScope OpenAI 兼容端点）。"""
    from openai import OpenAI
    from ragas.llms import llm_factory

    from app.core.settings import get_settings

    cfg = get_settings()
    if not cfg.llm.configured:
        raise RuntimeError("未配置 LLM__API_KEY 或 DASHSCOPE_API_KEY")

    client = OpenAI(
        api_key=cfg.llm.api_key.get_secret_value(),
        base_url=cfg.llm.base_url,
        timeout=cfg.spec.generator.timeout_s,
    )
    return llm_factory(cfg.spec.generator.model, client=client)


def run_ragas(samples: list[RagasSample]) -> dict[str, float]:
    """对评测样本跑 RAGAS 的 faithfulness 与 context_recall。

    返回 {"faithfulness": float, "context_recall": float}；失败抛异常，
    由调用方决定是否回退规则版。
    """
    from ragas import EvaluationDataset, evaluate
    from ragas.dataset_schema import SingleTurnSample
    from ragas.metrics.collections import context_recall, faithfulness

    llm = build_llm()
    ragas_samples = [
        SingleTurnSample(
            user_input=s.user_input,
            reference=s.reference,
            retrieved_contexts=s.retrieved_contexts,
            response=s.response,
        )
        for s in samples
    ]
    dataset = EvaluationDataset(samples=ragas_samples)
    result = evaluate(
        dataset,
        metrics=[faithfulness, context_recall],
        llm=llm,
        show_progress=False,
    )
    return {
        "faithfulness": float(result["faithfulness"]),
        "context_recall": float(result["context_recall"]),
    }
