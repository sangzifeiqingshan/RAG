"""评测指标计算：golden_200 上的五项指标。

对齐规格书 6.1 与 task_spec 的 eval_metrics：
  - context_recall    金标证据进入检索上下文的比例（hit@3 语义，离线可算）
  - citation_accuracy 引用溯源有效性（越界引用比例 / 引用子串校验，离线可算）
  - refusal_rate      域外问题正确拒答率（负例应拒答）
  - faithfulness      答案忠实度（RAGAS 蕴含判定；未配置时降级为规则）
  - p95_latency       端到端 P95 延迟

指标计算全部是纯函数，输入为逐条评测结果，便于单元测试；RAGAS 的真实 LLM
判定由 `scripts/eval.py` 在运行时接入。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(slots=True)
class SampleResult:
    """单条样本的评测结果。"""

    qid: str
    type: str
    expected: str
    gold_evidence: list[str] = field(default_factory=list)
    # 检索结果
    contexts_text: str = ""
    rerank_top1: float = 0.0
    refused: bool = False
    refuse_reason: str = ""
    # 生成结果
    answer: str = ""
    citations: int = 0
    invalid_indices: int = 0
    coverage: float = 0.0
    # 延迟
    elapsed_ms: int = 0


@dataclass(slots=True)
class EvalMetrics:
    """聚合后的五项指标与辅助统计。"""

    context_recall: float = 0.0
    citation_accuracy: float = 0.0
    # 域内误拒率（越低越好）
    domain_refusal_rate: float = 0.0
    # 负例正确拒答率（越高越好）
    negative_refusal_rate: float = 0.0
    faithfulness: float = 0.0
    p95_latency: float = 0.0
    answered: int = 0
    refused: int = 0
    total: int = 0
    # 分母计数：没有负例时 negative_refusal_rate 无意义，报告要显示「未测」
    domain_total: int = 0
    negative_total: int = 0


def _hit(contexts_text: str, gold: list[str]) -> bool:
    if not gold:
        return False
    return any(keyword in contexts_text for keyword in gold)


def context_recall(results: list[SampleResult]) -> float:
    """金标证据进入检索上下文的域内样本占比。"""
    domain = [r for r in results if r.type == "in_domain" and not r.refused]
    if not domain:
        return 0.0
    hit = sum(1 for r in domain if _hit(r.contexts_text, r.gold_evidence))
    return hit / len(domain)


def citation_accuracy(results: list[SampleResult]) -> float:
    """引用溯源准确率：有引用且无越界编号的已答样本占比。"""
    answered = [r for r in results if r.answer and not r.refused]
    if not answered:
        return 0.0
    ok = sum(1 for r in answered if r.citations > 0 and r.invalid_indices == 0)
    return ok / len(answered)


def domain_refusal_rate(results: list[SampleResult]) -> float:
    """域内样本被误拒的比例。越低越好，规格阈值 0.15。

    这是「该答的答了没有」，和下面的负例拒答率是**两个方向**的指标，
    早先共用一个 refusal_rate 名字，报告里拿 0.6 去比 0.15 完全没法读。
    """
    domain = [r for r in results if r.type == "in_domain"]
    if not domain:
        return 0.0
    return sum(1 for r in domain if r.refused) / len(domain)


def negative_refusal_rate(results: list[SampleResult]) -> float:
    """域外（难负例 + 无关负例）被正确拒答的比例。越高越好，目标 0.9。"""
    negatives = [r for r in results if r.type in {"hard_negative", "easy_negative"}]
    if not negatives:
        return 0.0
    refused = sum(1 for r in negatives if r.refused)
    return refused / len(negatives)


def faithfulness(results: list[SampleResult]) -> float:
    """忠实度的规则降级：已答且被引用覆盖（coverage >= 0.5）的域内样本占比。

    真实 RAGAS 蕴含判定在 scripts/eval.py 中接入后覆盖此值。
    """
    domain = [r for r in results if r.type == "in_domain" and not r.refused and r.answer]
    if not domain:
        return 0.0
    ok = sum(1 for r in domain if r.coverage >= 0.5)
    return ok / len(domain)


def _percentile(values: list[float], ratio: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(int(len(ordered) * ratio), len(ordered) - 1)
    return ordered[index]


def p95_latency(results: list[SampleResult]) -> float:
    """端到端延迟 P95（毫秒）。"""
    values = [float(r.elapsed_ms) for r in results if r.elapsed_ms > 0]
    return _percentile(values, 0.95)


def aggregate(results: list[SampleResult]) -> EvalMetrics:
    return EvalMetrics(
        context_recall=round(context_recall(results), 4),
        citation_accuracy=round(citation_accuracy(results), 4),
        domain_refusal_rate=round(domain_refusal_rate(results), 4),
        negative_refusal_rate=round(negative_refusal_rate(results), 4),
        faithfulness=round(faithfulness(results), 4),
        p95_latency=round(p95_latency(results), 1),
        answered=sum(1 for r in results if r.answer and not r.refused),
        refused=sum(1 for r in results if r.refused),
        total=len(results),
        domain_total=sum(1 for r in results if r.type == "in_domain"),
        negative_total=sum(1 for r in results if r.type in {"hard_negative", "easy_negative"}),
    )
