"""批量评测：把 `data/eval/document_parsing_v2` 里的样本跑一遍，输出各项指标。

用法：
    python -m scripts.eval_parsing --samples data/eval/document_parsing_v2/samples \
                                   --gold   data/eval/document_parsing_v2/gold \
                                   --out    logs/parsing_eval.json

设计：
- 只做评测，不写业务数据；
- 找不到样本或标注损坏 → 记 skipped，不中断整批；
- 指标分开报（见 evaluation.evaluator），不给综合分。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.ingest.evaluation.evaluator import evaluate_document  # noqa: E402
from app.services.ingest.evaluation.rag_metrics import (  # noqa: E402
    mrr as mrr_metric,
)
from app.services.ingest.evaluation.rag_metrics import (
    recall_at_k as recall_at_k_metric,
)
from app.services.ingest.evaluation.rag_metrics import (
    summarize_rag,
)
from app.services.ingest.parser_registry import ENGINE_LAYOUT, parse_to_ir  # noqa: E402

SUPPORTED = {".pdf", ".docx", ".pptx"}
METRIC_KEYS = [
    "cer",
    "wer",
    "block_type_accuracy",
    "reading_order_accuracy",
    "bbox_iou",
    "table_structure",
    "table_cell_accuracy",
    "table_detection_precision",
    "table_detection_recall",
]


def index_samples(samples_dir: Path) -> dict[str, Path]:
    table: dict[str, Path] = {}
    if not samples_dir.exists():
        return table
    for path in samples_dir.rglob("*"):
        if path.is_file() and path.suffix.lower() in SUPPORTED:
            table[path.stem] = path
    return table


def run(
    samples_dir: str | Path,
    gold_dir: str | Path,
    *,
    engine: str = ENGINE_LAYOUT,
    limit: int = 0,
) -> dict:
    samples_dir = Path(samples_dir)
    gold_dir = Path(gold_dir)
    sample_map = index_samples(samples_dir)

    details: list[dict] = []
    skipped: list[dict] = []
    gold_files = sorted(gold_dir.rglob("*.json")) if gold_dir.exists() else []
    if limit:
        gold_files = gold_files[:limit]

    for gold_path in gold_files:
        try:
            gold = json.loads(gold_path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            skipped.append({"gold": gold_path.name, "reason": f"标注解析失败：{type(exc).__name__}"})
            continue

        sample = sample_map.get(gold_path.stem)
        if sample is None:
            skipped.append({"gold": gold_path.name, "reason": "找不到对应样本"})
            continue

        try:
            ir = parse_to_ir(sample, gold.get("doc_id") or gold_path.stem, engine=engine)
        except Exception as exc:  # noqa: BLE001
            skipped.append({"gold": gold_path.name, "reason": f"解析失败：{type(exc).__name__}"})
            continue

        try:
            metrics = evaluate_document(ir, gold)
        except Exception as exc:  # noqa: BLE001
            skipped.append({"gold": gold_path.name, "reason": f"评测失败：{type(exc).__name__}"})
            continue

        metrics["sample"] = str(sample.relative_to(ROOT)) if sample.is_relative_to(ROOT) else str(sample)
        details.append(metrics)

    summary: dict[str, float | int | None] = {}
    for key in METRIC_KEYS:
        values = [row[key] for row in details if isinstance(row.get(key), (int, float))]
        summary[key] = round(sum(values) / len(values), 4) if values else None

    return {
        "samples": len(details),
        "skipped": len(skipped),
        "engine": engine,
        "summary": summary,
        "details": details,
        "skipped_items": skipped,
    }


def _print_summary(report: dict) -> None:
    print(f"\n样本 {report['samples']} ｜ 跳过 {report['skipped']} ｜ 引擎 {report['engine']}")
    print("-" * 62)
    print(f"{'指标':<26}{'均值':>10}")
    print("-" * 62)
    for key, value in report["summary"].items():
        shown = "—（未测）" if value is None else f"{value:.4f}"
        print(f"{key:<26}{shown:>10}")
    if report["skipped_items"]:
        print("-" * 62)
        for item in report["skipped_items"]:
            print(f"跳过：{item['gold']} —— {item['reason']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="复杂文档解析评测")
    parser.add_argument(
        "--samples", default=str(ROOT / "data" / "eval" / "document_parsing_v2" / "samples")
    )
    parser.add_argument(
        "--gold", default=str(ROOT / "data" / "eval" / "document_parsing_v2" / "gold")
    )
    parser.add_argument("--out", default=str(ROOT / "logs" / "parsing_eval.json"))
    parser.add_argument("--engine", default=ENGINE_LAYOUT, choices=["layout", "legacy"])
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--strict", action="store_true", help="有跳过项时返回非零退出码")
    parser.add_argument("--md", default="", help="Markdown 报告输出路径（默认与 --out 同名 .md）")
    parser.add_argument("--compare", default="", help="逗号分隔引擎列表，如 legacy,layout（输出对比）")
    parser.add_argument("--rag", action="store_true", help="同时执行 RAG 效果评测（真实入库+检索，需要 MySQL/Milvus）")
    args = parser.parse_args(argv)

    if args.compare:
        engines = [item.strip() for item in args.compare.split(",") if item.strip()]
        comparison = compare_engines(args.samples, args.gold, engines, limit=args.limit, rag=args.rag)
        out = Path(args.out or ROOT / "logs" / "parsing_eval_compare.json")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(comparison, ensure_ascii=False, indent=2), encoding="utf-8")
        md_path = Path(args.md) if args.md else out.with_suffix(".md")
        md_path.write_text(compare_markdown(comparison), encoding="utf-8")
        print(
            "对比完成："
            + ", ".join(f"{engine}={comparison['sample_counts'][engine]}样本" for engine in engines)
        )
        print(f"\n对比报告：{out} / {md_path}")
        return 0

    report = run(args.samples, args.gold, engine=args.engine, limit=args.limit)
    _print_summary(report)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path = Path(args.md) if args.md else out.with_suffix(".md")
    md_path.write_text(markdown_report(report), encoding="utf-8")
    print(f"\n明细已写入 {out} / {md_path}")

    if args.strict and report["skipped"]:
        return 1
    return 0


def run_rag(samples_dir, gold_dir, engine: str, limit: int = 0) -> dict:  # noqa: ANN001
    """RAG 效果评测：真实入库（engine）→ 真实检索 → Recall@K / MRR / 耗时。

    使用真实 MySQL + Milvus（每引擎独立临时 kb，评测后删除）。
    合成样本；QA 标注来自构造时的已知内容。
    """
    import time
    import uuid

    from app.core.db import SessionLocal
    from app.models.kb import KnowledgeBase
    from app.models.user import User
    from app.services import knowledge
    from app.services.ingest.ocr import OcrService, RapidOcrProvider
    from app.services.ingest.persist import active_versions_for_kbs
    from app.services.retrieve.filters import QueryFilters, UserContext
    from app.services.retrieve.pipeline import retrieve
    from sqlalchemy import select as sa_select

    sample_map = index_samples(Path(samples_dir))
    gold_files = sorted(Path(gold_dir).rglob("*.json")) if Path(gold_dir).exists() else []
    if limit:
        gold_files = gold_files[:limit]

    tag = uuid.uuid4().hex[:8]
    session = SessionLocal()
    rows: list[dict] = []
    skipped: list[dict] = []
    try:
        user = session.scalar(sa_select(User).where(User.username == f"eval_{engine}_{tag}"))
        if user is None:
            user = User(username=f"eval_{engine}_{tag}", password_hash="x")
            session.add(user)
            session.commit()
        kb = KnowledgeBase(kb_id=f"kb_eval_{engine}_{tag}", name=f"eval-{engine}", owner_id=user.id)
        session.add(kb)
        session.commit()

        for gold_path in gold_files:
            try:
                gold = json.loads(gold_path.read_text(encoding="utf-8"))
            except Exception as exc:  # noqa: BLE001
                skipped.append({"gold": gold_path.name, "reason": f"标注解析失败：{type(exc).__name__}"})
                continue
            qa = gold.get("qa")
            if not qa:
                skipped.append({"gold": gold_path.name, "reason": "缺少 QA 标注"})
                continue
            sample = sample_map.get(gold_path.stem)
            if sample is None:
                skipped.append({"gold": gold_path.name, "reason": "找不到对应样本"})
                continue

            started = time.perf_counter()
            try:
                kwargs = {}
                if gold.get("requires_ocr") and engine == "layout":
                    kwargs["ocr_service"] = OcrService(RapidOcrProvider())
                doc, _, _, warnings = knowledge.ingest_document(
                    session,
                    kb,
                    user.id,
                    sample.name,
                    sample.read_bytes(),
                    chunk_size=300,
                    chunk_overlap=60,
                    retrieval_mode="hybrid",
                    engine=engine,
                    **kwargs,
                )
                ingest_ms = int((time.perf_counter() - started) * 1000)
            except Exception as exc:  # noqa: BLE001
                session.rollback()
                skipped.append({"gold": gold_path.name, "reason": f"入库失败：{type(exc).__name__}"})
                continue

            doc_versions = active_versions_for_kbs(session, [kb.kb_id])
            ctx = UserContext(tenant_id=kb.tenant_id, kb_ids=[kb.kb_id])
            r_started = time.perf_counter()
            result = retrieve(qa["question"], ctx, QueryFilters(doc_versions=doc_versions))
            retrieval_ms = int((time.perf_counter() - r_started) * 1000)
            texts = [context.text for context in result.contexts]

            rows.append(
                {
                    "doc_id": doc.doc_id,
                    "gold": gold_path.name,
                    "question": qa["question"],
                    "expected": qa["expected"],
                    "recall_at_5": recall_at_k_metric(texts, qa["expected"], 5),
                    "recall_at_10": recall_at_k_metric(texts, qa["expected"], 10),
                    "mrr": round(mrr_metric(texts, qa["expected"], 10), 4),
                    "ingest_ms": ingest_ms,
                    "retrieval_ms": retrieval_ms,
                    "warnings": len(warnings),
                    "contexts": len(texts),
                }
            )
    finally:
        session.close()

    # 清理临时库（含文档与向量）
    try:
        clean = SessionLocal()
        kb_row = clean.scalar(sa_select(KnowledgeBase).where(KnowledgeBase.kb_id == kb.kb_id))
        owner = clean.get(User, kb_row.owner_id)
        if kb_row:
            knowledge.delete_kb(clean, kb.kb_id, kb_row.owner_id)
            _ = owner
        clean.close()
    except Exception:  # noqa: BLE001
        pass

    return {
        "engine": engine,
        "samples": len(rows),
        "skipped": len(skipped),
        "rag_summary": summarize_rag(rows),
        "rag_details": rows,
        "skipped_items": skipped,
    }


def compare_engines(samples_dir, gold_dir, engines: list[str], limit: int = 0, rag: bool = False) -> dict:  # noqa: ANN001
    runs = {engine: run(samples_dir, gold_dir, engine=engine, limit=limit) for engine in engines}
    rag_runs = {engine: run_rag(samples_dir, gold_dir, engine, limit=limit) for engine in engines} if rag else {}
    metrics = METRIC_KEYS
    rows = {}
    for metric in metrics:
        values = {}
        for engine, report in runs.items():
            value = report["summary"].get(metric)
            values[engine] = value if value is not None else "NO_DATA"
        base = runs[engines[0]]["summary"].get(metric)
        last = runs[engines[-1]]["summary"].get(metric)
        delta = (
            round(last - base, 4)
            if isinstance(base, (int, float)) and isinstance(last, (int, float))
            else "NO_DATA"
        )
        rows[metric] = {"values": values, "delta": delta}
    return {
        "engines": engines,
        "sample_counts": {engine: report["samples"] for engine, report in runs.items()},
        "skipped": {engine: report["skipped"] for engine, report in runs.items()},
        "metrics": rows,
        "rag": {engine: report["rag_summary"] for engine, report in rag_runs.items()} if rag_runs else None,
        "rag_details": {engine: report["rag_details"] for engine, report in rag_runs.items()} if rag_runs else None,
        "rag_skipped": {engine: report["skipped"] for engine, report in rag_runs.items()} if rag_runs else None,
        "rag_skipped_items": {engine: report["skipped_items"] for engine, report in rag_runs.items()} if rag_runs else None,
        "synthetic": True,
    }


def compare_markdown(comparison: dict) -> str:
    engines = comparison["engines"]
    lines = [
        "# 解析评测对比报告（合成样本，`synthetic: true`）",
        "",
        f"引擎：{' vs '.join(engines)} ｜ 样本数："
        + " / ".join(f"{engine}={count}" for engine, count in comparison["sample_counts"].items())
        + " ｜ 跳过："
        + " / ".join(f"{engine}={count}" for engine, count in comparison["skipped"].items()),
        "",
        "> ⚠️ 本报告基于**合成样本**，只验证解析器机械能力，不代表真实生产文档效果。",
        "",
        f"| 指标 | {engines[0]} | {engines[-1]} | 提升幅度 |",
        "|---|---|---|---|",
    ]
    for metric, row in comparison["metrics"].items():
        values = row["values"]
        cells = [str(values.get(engine, "NO_DATA")) for engine in engines]
        lines.append(f"| {metric} | {cells[0]} | {cells[-1]} | {row['delta']} |")

    rag = comparison.get("rag")
    if rag:
        lines += ["", "## RAG 效果（真实入库+检索，合成 QA）", "", "| 指标 | " + " | ".join(engines) + " |", "|---|" + "---|" * len(engines)]
        keys = ["recall_at_5", "recall_at_10", "mrr", "ingest_ms", "retrieval_ms", "hits"]
        for key in keys:
            cells = [str(rag.get(engine, {}).get(key, "NO_DATA")) for engine in engines]
            lines.append(f"| {key} | " + " | ".join(cells) + " |")
        lines.append("")
    return "\n".join(lines)


def markdown_report(report: dict) -> str:
    lines = [
        "# 解析评测报告",
        "",
        f"引擎：{report['engine']} ｜ 样本 {report['samples']} ｜ 跳过 {report['skipped']}",
        "",
        "| 指标 | 值 |",
        "|---|---|",
    ]
    for key, value in report["summary"].items():
        shown = "NO_DATA" if value is None else f"{value:.4f}"
        lines.append(f"| {key} | {shown} |")
    lines.append("")
    lines.append("## 明细")
    for item in report["details"]:
        lines.append(
            f"- {item.get('doc_id')}：CER={item.get('cer')}，结构={item.get('table_structure')}，"
            f"阅读序={item.get('reading_order_accuracy')}"
        )
    if report["skipped_items"]:
        lines.append("")
        lines.append("## 跳过项")
        for item in report["skipped_items"]:
            lines.append(f"- {item['gold']}：{item['reason']}")
    lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(main())
