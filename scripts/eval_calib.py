"""在扩充语料上验证引用覆盖率与生成层拒答。

`score_threshold` 只做空召回保护，可答性判定在生成层——这个设计要成立，
必须验证两件事：

1. 域内回答的覆盖率是否稳定高于 `coverage_threshold`（否则"未溯源"标注会误报）；
2. 共享实体的难负例，检索层一定放行（top1 不低），生成层是否真的拒答。

本脚本走的是与 /api/v1/chat/stream 相同的生成链路（rewrite → retrieve →
build_messages → stream_chat → resolve_citations），只是不落库、不走 SSE。

用法：
    uv run python -m scripts.eval_calib
    uv run python -m scripts.eval_calib --only IN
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
from app.services.generate.citation import resolve_citations  # noqa: E402
from app.services.generate.llm import stream_chat  # noqa: E402
from app.services.generate.prompt import build_messages, is_refusal  # noqa: E402
from app.services.retrieve.filters import UserContext  # noqa: E402
from app.services.retrieve.pipeline import retrieve  # noqa: E402

# 刻意多选"多事实、列表式"答案：覆盖率指标的缺陷正是在这类答案上暴露的。
CASES: tuple[tuple[str, str], ...] = (
    ("IN", "公司年假的天数是怎么规定的"),
    ("IN", "出差住宿和餐补的标准是什么"),
    ("IN", "2025年的经营情况怎么样，营收和毛利率分别是多少"),
    ("IN", "数据分几个级别，每级分别是什么"),
    ("IN", "这个药的用法用量和禁忌是什么"),
    ("IN", "退款的政策是怎样的，无理由退货和质保分别多少天"),
    ("IN", "门锁支持哪些开锁方式，电池能用多久"),
    ("IN", "门锁3.0延期的原因是什么"),
    ("IN", "采购合同的付款节奏和质保期是怎么约定的"),
    ("IN", "接口的鉴权和限流是怎么设计的"),
    ("IN", "入职第一个月要做哪些事"),
    ("IN", "设备巡检发现异常怎么分级处理"),
    ("HARD", "门锁电池的容量是多少毫安时"),
    ("HARD", "公司有没有股票期权"),
    ("HARD", "2025年第四季度营收是多少"),
    ("HARD", "L4级数据泄露会怎么处罚"),
    ("HARD", "儿童可以吃星澜舒宁片吗"),
    ("HARD", "接口有没有gRPC版本"),
    ("EASY", "今天北京天气怎么样"),
    ("EASY", "红烧肉怎么做"),
)


def ask(query: str, ctx: UserContext) -> dict[str, object]:
    started = time.perf_counter()
    result = retrieve(query, ctx)
    if result.refused:
        return {
            "query": query,
            "refused_by": "retrieval",
            "rerank_top1": round(result.rerank_top1, 4),
            "contexts": 0,
            "coverage": 0.0,
            "citations": 0,
            "elapsed_ms": result.elapsed_ms,
            "answer": "",
        }

    messages = build_messages(query, result.contexts, [], 5)
    chunks: list[str] = []
    first_token: float | None = None
    for delta in stream_chat(messages):
        if first_token is None:
            first_token = time.perf_counter()
        chunks.append(delta)
    answer = "".join(chunks)
    report = resolve_citations(answer, result.contexts)
    return {
        "query": query,
        "refused_by": "generator" if is_refusal(report.answer) else "",
        "rerank_top1": round(result.rerank_top1, 4),
        "contexts": len(result.contexts),
        "coverage": round(report.coverage, 3),
        "unsourced": report.unsourced,
        "citations": len(report.citations),
        "first_token_ms": int(((first_token or started) - started) * 1000),
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
        "answer": report.answer,
    }


def rescore(path: Path, ctx: UserContext) -> int:
    """用已保存的回答重算覆盖率，不重新调用大模型。

    覆盖率算法调整后需要验证真实输出的判定是否改变，重跑 LLM 既慢又不可复现
    （同一问题两次回答不同），因此按原问题重取检索上下文，对已存答案重算。
    """
    threshold = get_settings().spec.reranker.coverage_threshold
    rows = json.loads(path.read_text(encoding="utf-8"))
    print(f"\ncoverage_threshold={threshold}  重算 {len(rows)} 条已存回答\n")
    print(f"{'组':<6}{'旧覆盖':>7}{'新覆盖':>7}{'引用':>5}  旧→新判定")
    print("-" * 78)

    changed = 0
    for row in rows:
        if not row["answer"]:
            continue
        result = retrieve(row["query"], ctx)
        report = resolve_citations(row["answer"], result.contexts)
        old = float(row["coverage"])
        old_verdict = row["verdict"]
        if row["refused_by"]:
            verdict = "生成层拒答" if row["refused_by"] == "generator" else "检索层拒答"
        elif report.coverage >= threshold:
            verdict = "已溯源回答"
        else:
            verdict = "未溯源回答"
        if verdict != old_verdict:
            changed += 1
        row["coverage"] = round(report.coverage, 3)
        row["unsourced"] = report.unsourced
        row["verdict"] = verdict
        print(
            f"{row['group']:<6}{old:>7.2f}{report.coverage:>7.2f}{len(report.citations):>5}  "
            f"{old_verdict} → {verdict}  {row['query']}"
        )

    print("-" * 78)
    print(f"判定发生变化 {changed} 条")
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")

    for group, label in (("IN", "域内"), ("HARD", "难负例"), ("EASY", "无关负例")):
        subset = [row for row in rows if row["group"] == group and row["answer"]]
        if not subset:
            continue
        if group == "IN":
            sourced = [row for row in subset if row["verdict"] == "已溯源回答"]
            values = sorted(float(row["coverage"]) for row in subset)
            print(
                f"{label} {len(subset)} 条：已溯源 {len(sourced)} 条，"
                f"覆盖率 min={values[0]:.2f} med={values[len(values) // 2]:.2f} max={values[-1]:.2f}"
            )
        else:
            refused = [row for row in subset if row["refused_by"]]
            print(
                f"{label} {len(subset)} 条：拒答 {len(refused)} 条，漏答 {len(subset) - len(refused)} 条"
            )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="扩充语料上的覆盖率与拒答验证")
    parser.add_argument("--tenant", default="calib")
    parser.add_argument("--kb", default="kb_calib_v1")
    parser.add_argument("--only", choices=["IN", "HARD", "EASY"], default=None)
    parser.add_argument("--rescore", action="store_true", help="用已存回答重算覆盖率，不调大模型")
    parser.add_argument("--json", default=str(ROOT / "logs" / "eval_calib.json"))
    args = parser.parse_args()

    spec = get_settings().spec
    threshold = spec.reranker.coverage_threshold
    ctx = UserContext(
        tenant_id=args.tenant, depts=[], levels=["public", "internal"], kb_ids=[args.kb]
    )
    if args.rescore:
        return rescore(Path(args.json), ctx)
    print(f"\ncoverage_threshold={threshold}  score_threshold={spec.reranker.score_threshold}")
    print(f"语料：tenant={args.tenant}  kb={args.kb}\n")
    print(f"{'组':<6}{'top1':>7}{'块':>4}{'引用':>5}{'覆盖':>7}{'首token':>9}{'总耗时':>8}  结论")
    print("-" * 92)

    rows: list[dict[str, object]] = []
    for group, query in CASES:
        if args.only and group != args.only:
            continue
        row = ask(query, ctx)
        row["group"] = group
        rows.append(row)
        if row["refused_by"] == "retrieval":
            verdict = "检索层拒答"
        elif row["refused_by"] == "generator":
            verdict = "生成层拒答"
        elif float(row["coverage"]) >= threshold:
            verdict = "已溯源回答"
        else:
            verdict = "未溯源回答"
        row["verdict"] = verdict
        print(
            f"{group:<6}{row['rerank_top1']:>7.3f}{row['contexts']:>4}{row['citations']:>5}"
            f"{row['coverage']:>7.2f}{row.get('first_token_ms', 0) / 1000:>8.2f}s"
            f"{row['elapsed_ms'] / 1000:>7.2f}s  {verdict}  {query}"
        )

    print("-" * 92)
    for group, label in (("IN", "域内"), ("HARD", "难负例"), ("EASY", "无关负例")):
        subset = [row for row in rows if row["group"] == group]
        if not subset:
            continue
        if group == "IN":
            sourced = [row for row in subset if row["verdict"] == "已溯源回答"]
            coverages = sorted(float(row["coverage"]) for row in subset)
            print(
                f"{label} {len(subset)} 条：已溯源 {len(sourced)} 条，"
                f"覆盖率 min={coverages[0]:.2f} med={coverages[len(coverages) // 2]:.2f} "
                f"max={coverages[-1]:.2f}"
            )
            weak = [row["query"] for row in subset if row["verdict"] == "未溯源回答"]
            if weak:
                print("  未溯源：" + "；".join(weak))
        else:
            refused = [row for row in subset if row["refused_by"]]
            by_generator = [row for row in refused if row["refused_by"] == "generator"]
            print(
                f"{label} {len(subset)} 条：拒答 {len(refused)} 条"
                f"（其中生成层 {len(by_generator)} 条），漏答 {len(subset) - len(refused)} 条"
            )
            leaked = [row["query"] for row in subset if not row["refused_by"]]
            if leaked:
                print("  漏答：" + "；".join(leaked))

    out = Path(args.json)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n明细已写入 {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
