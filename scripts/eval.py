"""golden_200 评测：走完整 RAG 链路，计算五项指标。

对 data/eval/golden_200.jsonl 的每条样本执行 检索 → 生成 → 引用校验，
聚合 context_recall / citation_accuracy / refusal_rate / faithfulness / p95_latency。

支持两种模式：
  --retrieval-only  只跑检索层，验证 context_recall 与拒答，不调用大模型
                    （无需 DASHSCOPE_API_KEY，可离线快速回归）
  默认              跑完整链路（检索 + 生成），faithfulness 走规则降级

用法：
    uv run python -m scripts.eval --dataset data/eval/golden_200.jsonl
    uv run python -m scripts.eval --dataset data/eval/golden_smoke.jsonl --retrieval-only
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.settings import get_settings  # noqa: E402
from app.services.eval.metrics import SampleResult, aggregate  # noqa: E402
from app.services.retrieve.filters import UserContext  # noqa: E402
from app.services.retrieve.pipeline import retrieve  # noqa: E402

DEFAULT_TENANT = "calib"


def load_dataset(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def run_retrieval(sample: dict, ctx: UserContext) -> SampleResult:
    started = time.perf_counter()
    result = retrieve(sample["question"], ctx)
    elapsed = int((time.perf_counter() - started) * 1000)
    return SampleResult(
        qid=sample["id"],
        type=sample["type"],
        expected=sample["expected"],
        gold_evidence=list(sample.get("gold_evidence", [])),
        contexts_text="\n".join(c.text for c in result.contexts),
        rerank_top1=result.rerank_top1,
        refused=result.refused,
        refuse_reason=result.refuse_reason,
        elapsed_ms=elapsed,
    )


def run_full(sample: dict, ctx: UserContext) -> tuple[SampleResult, list[str]]:
    from app.services.generate.citation import resolve_citations
    from app.services.generate.llm import stream_chat
    from app.services.generate.prompt import build_messages, is_refusal

    started = time.perf_counter()
    result = retrieve(sample["question"], ctx)
    contexts_text = [c.text for c in result.contexts]
    row = SampleResult(
        qid=sample["id"],
        type=sample["type"],
        expected=sample["expected"],
        gold_evidence=list(sample.get("gold_evidence", [])),
        contexts_text="\n".join(contexts_text),
        rerank_top1=result.rerank_top1,
        refused=result.refused,
        refuse_reason=result.refuse_reason,
    )
    if row.refused:
        row.elapsed_ms = int((time.perf_counter() - started) * 1000)
        return row, contexts_text

    messages = build_messages(sample["question"], result.contexts, [], 5)
    chunks: list[str] = []
    for delta in stream_chat(messages):
        chunks.append(delta)
    answer = "".join(chunks)
    report = resolve_citations(answer, result.contexts)

    # 生成层拒答也是拒答。早先只认检索层的 refused，导致模型明明回了
    # 「当前知识库中没有找到…」，却被算成「已回答」——既拉低引用准确率
    # （拒答话术当然没有引用），又让负例拒答率凭空少一截。
    if is_refusal(report.answer):
        row.refused = True
        row.refuse_reason = "生成层拒答"
        row.answer = ""
    else:
        row.answer = report.answer
        row.citations = len(report.citations)
        row.invalid_indices = len(report.invalid_indices)
        row.coverage = report.coverage

    row.elapsed_ms = int((time.perf_counter() - started) * 1000)
    return row, contexts_text


def _load_previous(out: Path, dataset: Path, retrieval_only: bool) -> dict | None:
    """读上一次同数据集的评测结果，用于对比。模式不同则不比较（口径不同）。"""
    if not out.is_file():
        return None
    try:
        data = json.loads(out.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    if data.get("dataset") != dataset.name:
        return None
    expected = "retrieval_only" if retrieval_only else "full"
    if data.get("mode") != expected:
        return None
    return data if isinstance(data.get("metrics"), dict) else None


def main() -> int:
    parser = argparse.ArgumentParser(description="golden_200 评测")
    parser.add_argument("--dataset", default=str(ROOT / "data" / "eval" / "golden_200.jsonl"))
    parser.add_argument("--tenant", default=DEFAULT_TENANT)
    parser.add_argument("--kb", default="", help="覆盖评测集里的 kb_id，指向当前知识库")
    parser.add_argument("--limit", type=int, default=0, help="只跑前 N 条，便于小样本快速回归")
    parser.add_argument(
        "--delay",
        type=float,
        default=0.0,
        help="每条样本之间停顿 N 秒，避免连续打满上游 QPS",
    )
    parser.add_argument(
        "--per-type",
        type=int,
        default=0,
        help="每类取 N 条（域内/难负例/无关负例各 N 条），小样本也能覆盖三类",
    )
    parser.add_argument("--retrieval-only", action="store_true", help="只跑检索层，不调大模型")
    parser.add_argument(
        "--ragas", action="store_true", help="用 RAGAS 计算 faithfulness/context_recall"
    )
    parser.add_argument("--auto-tune", action="store_true", help="根据评测结果回写阈值")
    parser.add_argument("--json", default=str(ROOT / "logs" / "eval_golden.json"))
    args = parser.parse_args()

    dataset_path = Path(args.dataset)
    if not dataset_path.is_file():
        print(f"评测集不存在：{dataset_path}")
        return 1

    samples = load_dataset(dataset_path)
    if args.per_type > 0:
        # 按类型各取 N 条：只取前 N 条会全是域内样本，拒答率根本没被测到
        picked: list[dict] = []
        for kind in ("in_domain", "hard_negative", "easy_negative"):
            picked.extend([s for s in samples if s.get("type") == kind][: args.per_type])
        samples = picked
    elif args.limit > 0:
        samples = samples[: args.limit]
    kb_ids = [args.kb] if args.kb else sorted({s.get("kb_id", "kb_calib_v1") for s in samples})
    ctx = UserContext(tenant_id=args.tenant, depts=[], levels=["public", "internal"], kb_ids=kb_ids)

    spec = get_settings().spec
    print(f"\n评测集：{dataset_path.name}  共 {len(samples)} 条")
    print(f"检索范围：tenant={args.tenant}  kb={kb_ids}")
    mode = "仅检索" if args.retrieval_only else "完整链路（检索+生成）"
    if args.ragas:
        mode += " + RAGAS"
    print(f"模式：{mode}\n")

    # 评测进程是新进程，本地模型（bge-m3 / bge-reranker）首次调用要加载权重，
    # 不预热的话第一条样本会背上十几秒，把 p95 直接顶到 30s 以上——那是启动成本，
    # 不是线上延迟。这里先空跑一次检索，单独报告预热耗时。
    warm_started = time.perf_counter()
    retrieve("预热查询：年假怎么算", ctx)
    warm_ms = (time.perf_counter() - warm_started) * 1000
    print(f"模型预热：{warm_ms:.0f}ms（不计入指标）\n")

    results: list[SampleResult] = []
    contexts_by_qid: dict[str, list[str]] = {}
    for sample in samples:
        if args.retrieval_only:
            row = run_retrieval(sample, ctx)
        else:
            row, contexts_text = run_full(sample, ctx)
            contexts_by_qid[row.qid] = contexts_text
        results.append(row)
        mark = "拒答" if row.refused else ("回答" if row.answer else "检索")
        print(f"[{sample['type'][:6]:<6}] {mark:<3} {sample['question']}")
        if args.delay > 0:
            time.sleep(args.delay)

    metrics = aggregate(results)

    # RAGAS 覆盖 faithfulness / context_recall（失败回退规则版）
    ragas_metrics: dict[str, float] = {}
    if args.ragas and not args.retrieval_only:
        try:
            from app.services.eval.ragas_runner import RagasSample, run_ragas

            ragas_input = []
            for sample in samples:
                row = next((r for r in results if r.qid == sample["id"]), None)
                if row is None or row.refused or not row.answer:
                    continue
                ragas_input.append(
                    RagasSample(
                        user_input=sample["question"],
                        reference=sample.get("ground_truth", ""),
                        retrieved_contexts=contexts_by_qid.get(row.qid, []),
                        response=row.answer,
                    )
                )
            if ragas_input:
                ragas_metrics = run_ragas(ragas_input)
                print(
                    f"\nRAGAS 结果：faithfulness={ragas_metrics['faithfulness']:.4f} "
                    f"context_recall={ragas_metrics['context_recall']:.4f}"
                )
        except Exception as exc:  # noqa: BLE001 - RAGAS 失败回退规则版
            print(f"\nRAGAS 评测失败，回退规则版：{type(exc).__name__}: {exc}")

    if ragas_metrics:
        metrics.faithfulness = round(ragas_metrics["faithfulness"], 4)
        metrics.context_recall = round(ragas_metrics["context_recall"], 4)

    thresholds = spec.eval_metrics.thresholds if spec.eval_metrics.enabled else {}

    # 每个指标自带方向：误拒率和延迟是「越小越好」，其余是「越大越好」。
    # 方向错了，0.6 去比 0.15 这种毫无意义的对比就会出现在报告里。
    rows = (
        ("context_recall", metrics.context_recall, "context_recall", ">="),
        ("citation_accuracy", metrics.citation_accuracy, "citation_accuracy", ">="),
        ("domain_refusal_rate", metrics.domain_refusal_rate, "refusal_rate", "<="),
        (
            "negative_refusal_rate",
            metrics.negative_refusal_rate,
            "negative_refusal_rate",
            ">=",
        ),
        ("faithfulness", metrics.faithfulness, "faithfulness", ">="),
        # 阈值表里的 p95_latency 单位是秒，这里换算后再比
        ("p95_latency(s)", metrics.p95_latency / 1000, "p95_latency", "<="),
    )

    # 仅检索模式下没有生成结果，引用准确率与忠实度必然是 0——那是「没测」，
    # 不是「没达标」，标成未达标会让人误以为质量掉了。
    unmeasured = {"citation_accuracy", "faithfulness"} if args.retrieval_only else set()
    if metrics.negative_total == 0:
        unmeasured.add("negative_refusal_rate")
    if metrics.domain_total == 0:
        unmeasured.add("domain_refusal_rate")

    print("\n" + "=" * 74)
    print(f"{'指标':<22}{'实测':>9}{'目标':>9}{'判定':>8}")
    print("-" * 74)
    failed: list[str] = []
    for name, value, key, direction in rows:
        if name in unmeasured:
            print(f"{name:<22}{'—':>9}{'-':>9}{'未测':>8}")
            continue
        target = thresholds.get(key)
        if target is None:
            print(f"{name:<22}{value:>9.4f}{'-':>9}{'':>8}")
            continue
        if direction == ">=":
            ok = value >= target
        else:
            ok = value <= target
        if not ok:
            failed.append(name)
        print(
            f"{name:<22}{value:>9.4f}{f'{direction}{target:g}':>9}{'达标' if ok else '未达标':>8}"
        )

    print("-" * 74)
    print(f"总样本 {metrics.total} | 已回答 {metrics.answered} | 已拒答 {metrics.refused}")
    if failed:
        print(f"未达标：{'、'.join(failed)}")
    else:
        print("全部指标达标")

    by_stage: dict[str, int] = {}
    for item in results:
        if item.refused:
            stage = item.refuse_reason or "检索层拒答"
            by_stage[stage] = by_stage.get(stage, 0) + 1
    if by_stage:
        detail = "、".join(f"{name} {count}" for name, count in by_stage.items())
        print(f"拒答来源：{detail}")

    slowest = sorted(
        (r for r in results if r.elapsed_ms), key=lambda r: r.elapsed_ms, reverse=True
    )[:3]
    if slowest and not args.retrieval_only:
        print("最慢三条：" + " / ".join(f"{r.qid} {r.elapsed_ms}ms" for r in slowest))

    # 阈值自动调参
    if args.auto_tune:
        try:
            from app.services.eval.tune import apply_patch, tune_thresholds

            in_top1 = [r.rerank_top1 for r in results if r.type == "in_domain" and not r.refused]
            in_coverage = [r.coverage for r in results if r.type == "in_domain" and not r.refused]
            patch = tune_thresholds(
                spec.reranker.score_threshold,
                spec.reranker.coverage_threshold,
                in_top1,
                in_coverage,
            )
            if patch.changed:
                path = apply_patch(patch)
                print(
                    f"\n阈值已回写 {path}：score_threshold={patch.score_threshold} "
                    f"coverage_threshold={patch.coverage_threshold}"
                )
            else:
                print("\n阈值无需调整（当前值已为推荐值）")
        except Exception as exc:  # noqa: BLE001
            print(f"\n阈值回写失败，保留现值：{type(exc).__name__}: {exc}")

    out = Path(args.json)
    out.parent.mkdir(parents=True, exist_ok=True)
    previous = _load_previous(out, dataset_path, args.retrieval_only)
    if previous:
        print(f"\n与上次对比（{previous['mode']}）：")
        print(f"{'指标':<22}{'上次':>9}{'本次':>9}{'变化':>10}")
        print("-" * 50)
        for key, value in (
            ("context_recall", metrics.context_recall),
            ("citation_accuracy", metrics.citation_accuracy),
            ("domain_refusal_rate", metrics.domain_refusal_rate),
            ("negative_refusal_rate", metrics.negative_refusal_rate),
            ("faithfulness", metrics.faithfulness),
        ):
            old_value = previous["metrics"].get(key)
            if old_value is None:
                continue
            delta = value - old_value
            arrow = "↑" if delta > 0.0005 else ("↓" if delta < -0.0005 else "=")
            print(f"{key:<22}{old_value:>9.4f}{value:>9.4f}{arrow + f' {delta:+.4f}':>10}")

    payload = {
        "dataset": dataset_path.name,
        "mode": "retrieval_only" if args.retrieval_only else "full",
        "metrics": {
            "context_recall": metrics.context_recall,
            "citation_accuracy": metrics.citation_accuracy,
            "domain_refusal_rate": metrics.domain_refusal_rate,
            "negative_refusal_rate": metrics.negative_refusal_rate,
            "faithfulness": metrics.faithfulness,
            "p95_latency": metrics.p95_latency,
        },
        "results": [
            {
                "id": r.qid,
                "type": r.type,
                "refused": r.refused,
                "answer": r.answer,
                "coverage": r.coverage,
                "citations": r.citations,
                "elapsed_ms": r.elapsed_ms,
            }
            for r in results
        ],
    }
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n明细已写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
