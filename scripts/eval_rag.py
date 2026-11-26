"""RAG 3.0 P0：问题级 RAG 评测（真实入库 + 检索 + 生成 + 可选 LLM 裁判）。

- 评测集：data/eval/rag3/qa_gold/questions.json（synthetic）；
- 语料：make_eval_samples 的 12 份合成文档（真实 MySQL + Milvus 入库）；
- scenario：
  - version_conflict：同名文档入 v1/v2 两版，问题只对新版本可答；
  - permission：目标文档入独立 kb（不在用户上下文）→ 期望拒答；
- 每次运行写 `logs/eval_runs/<run_id>/`（manifest.json + report.md）：
  时间、git rev、引擎、检索配置快照、评测集 hash、逐题结果、汇总。

用法：
    PYTHONPATH=backend python -m scripts.eval_rag --engine layout --judge
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.db import SessionLocal  # noqa: E402
from app.models.kb import KnowledgeBase  # noqa: E402
from app.models.user import User  # noqa: E402
from app.services import knowledge  # noqa: E402
from app.services.generate.citation import resolve_citations  # noqa: E402
from app.services.generate.llm import complete  # noqa: E402
from app.services.generate.prompt import build_messages  # noqa: E402
from app.services.ingest.evaluation.answer_eval import citation_support  # noqa: E402
from app.services.ingest.evaluation.judge import judge_answer, judge_faithfulness  # noqa: E402
from app.services.ingest.evaluation.qa_metrics import (  # noqa: E402
    hit_rate as hit_rate_metric,
)
from app.services.ingest.evaluation.qa_metrics import (  # noqa: E402
    mrr_at,
    ndcg_at,
    precision_at,
    recall_at,
    summarize_retrieval,
)
from app.services.ingest.ocr import OcrService, RapidOcrProvider  # noqa: E402
from app.services.ingest.persist import active_versions_for_kbs  # noqa: E402
from app.services.retrieve.filters import QueryFilters, UserContext  # noqa: E402
from app.services.retrieve.pipeline import retrieve  # noqa: E402

SAMPLES_DIR = ROOT / "data" / "eval" / "document_parsing_v2" / "samples"
QA_PATH = ROOT / "data" / "eval" / "rag3" / "qa_gold" / "questions.json"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def _git_rev() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True
        ).strip()
    except Exception:  # noqa: BLE001
        return "unknown"


def _config_snapshot() -> dict:
    from app.core.settings import get_settings

    spec = get_settings().spec
    retriever = spec.retriever
    return {
        "top_k": {
            "dense": retriever.top_k.dense,
            "sparse": retriever.top_k.sparse,
            "bm25": retriever.top_k.bm25,
            "fused": retriever.top_k.fused,
            "final": retriever.top_k.final,
        },
        "rrf_k": retriever.rrf_k,
        "weights": {
            "dense": retriever.weights.dense,
            "sparse": retriever.weights.sparse,
            "bm25": retriever.weights.bm25,
        },
        "reranker": {
            "model": spec.reranker.model,
            "top_n": spec.reranker.top_n,
            "score_threshold": spec.reranker.score_threshold,
        },
        "parsing_engine": spec.parsing.engine,
    }


def _build_docx(paragraphs: list[tuple[str, int]]) -> bytes:
    import io

    from docx import Document

    doc = Document()
    for text, level in paragraphs:
        if level == 1:
            doc.add_heading(text, level=1)
        else:
            doc.add_paragraph(text)
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def _sample_paths() -> dict[str, Path]:
    return {path.name: path for path in SAMPLES_DIR.rglob("*") if path.is_file()}


def run_qa_eval(*, engine: str = "layout", judge: bool = False, deep_judge: bool = False, limit: int = 0) -> dict:
    """跑一次问题级评测；返回完整结果（含 manifest 元数据）。"""
    import io

    from docx import Document

    dataset_path = QA_PATH
    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    questions = dataset["questions"]
    if limit:
        questions = questions[:limit]

    session = SessionLocal()
    tag = uuid.uuid4().hex[:8]
    started_at = datetime.now().isoformat(timespec="seconds")

    owner = session.scalar(__import__("sqlalchemy", fromlist=["select"]).select(User).where(User.username == f"rag3_{tag}"))
    if owner is None:
        owner = User(username=f"rag3_{tag}", password_hash="x")
        session.add(owner)
        session.commit()
    kb = KnowledgeBase(kb_id=f"kb_rag3_{tag}", name=f"rag3-{engine}", owner_id=owner.id)
    hidden_kb = KnowledgeBase(kb_id=f"kb_hidden_{tag}", name="hidden", owner_id=owner.id)
    session.add_all([kb, hidden_kb])
    session.commit()

    ocr_service = OcrService(RapidOcrProvider())
    rows: list[dict] = []
    skipped: list[dict] = []
    try:
        sample_paths = _sample_paths()

        def ingest(path: Path, target_kb: KnowledgeBase) -> str | None:
            kwargs = {}
            if path.suffix.lower() == ".pdf" and ("scan" in path.stem or path.stem in {"noisy", "scan1"}):
                kwargs["ocr_service"] = ocr_service
            try:
                doc, _, _, _ = knowledge.ingest_document(
                    session,
                    target_kb,
                    owner.id,
                    path.name,
                    path.read_bytes(),
                    chunk_size=300,
                    chunk_overlap=60,
                    retrieval_mode="hybrid",
                    engine=engine,
                    **kwargs,
                )
                return doc.doc_id
            except Exception as exc:  # noqa: BLE001
                session.rollback()
                skipped.append({"file": path.name, "reason": f"{type(exc).__name__}: {exc}"})
                return None

        # ① 入库 12 份合成文档（主 kb）
        for path in sample_paths.values():
            ingest(path, kb)

        # ② scenario 语料
        version_doc_id: str | None = None
        version_current: int | None = None
        for question in questions:
            scenario = question.get("scenario") or {}
            if scenario.get("type") == "version_conflict" and version_doc_id is None:
                filename = scenario["filename"]
                for text in (scenario["v1_text"], scenario["v2_text"]):
                    doc = Document()
                    doc.add_heading("Travel Reimbursement", level=1)
                    doc.add_paragraph(text)
                    buffer = io.BytesIO()
                    doc.save(buffer)
                    doc_row, _, _, _ = knowledge.ingest_document(
                        session, kb, owner.id, filename, buffer.getvalue(),
                        300, 60, "hybrid", engine=engine,
                    )
                    version_doc_id = doc_row.doc_id
                    version_current = __import__(
                        "app.services.ingest.persist", fromlist=["load_active_version"]
                    ).load_active_version(session, doc_row.doc_id)
            if scenario.get("type") == "permission" and not any(
                row.get("gold") == filename for row in skipped
            ):
                doc = Document()
                doc.add_heading("Confidential Memo", level=1)
                doc.add_paragraph(scenario["text"])
                buffer = io.BytesIO()
                doc.save(buffer)
                ingest_buffer = buffer.getvalue()
                ingest_secret = Path(ROOT / "data" / "uploads" / hidden_kb.kb_id / filename)
                ingest_secret.parent.mkdir(parents=True, exist_ok=True)
                ingest_secret.write_bytes(ingest_buffer)
                knowledge.ingest_document(
                    session, hidden_kb, owner.id, filename, ingest_buffer,
                    300, 60, "hybrid", engine=engine,
                )

        doc_versions = active_versions_for_kbs(session, [kb.kb_id])
        ctx = UserContext(tenant_id=kb.tenant_id, kb_ids=[kb.kb_id])
        filters = QueryFilters(doc_versions=doc_versions)

        # ③ 逐题评测
        for question in questions:
            row = {
                "question": question["question"],
                "question_type": question["question_type"],
                "answerable": question["answerable"],
                "synthetic": True,
            }
            started = time.perf_counter()
            result = retrieve(question["question"], ctx, filters)
            retrieval_ms = int((time.perf_counter() - started) * 1000)
            texts = [context.text for context in result.contexts]

            row["retrieval_ms"] = retrieval_ms
            row["refused"] = bool(result.refused)
            row["answerability"] = result.answerability
            row["contexts"] = len(texts)

            if not question["answerable"]:
                # 不可答问题：期望拒答
                row["refusal_correct"] = int(bool(result.refused))
                row["hit_rate"] = None
                if judge:
                    row["judge"] = None
                rows.append(row)
                continue

            # 检索命中判定用 retrieval_keys（词元），expected_answer 留给 LLM judge
            keys = question.get("retrieval_keys") or question["expected_answer"]
            row["recall_at_1"] = recall_at(texts, keys, 1)
            row["recall_at_3"] = recall_at(texts, keys, 3)
            row["recall_at_5"] = recall_at(texts, keys, 5)
            row["recall_at_10"] = recall_at(texts, keys, 10)
            row["precision_at_5"] = round(precision_at(texts, keys, 5), 4)
            row["ndcg_at_5"] = round(ndcg_at(texts, keys, 5), 4)
            row["mrr"] = round(mrr_at(texts, keys, 10), 4)
            row["hit_rate"] = hit_rate_metric(texts, keys)

            # 生成（复用生产 prompt；refused 时不生成）
            answer = ""
            citations: list = []
            coverage = 0.0
            if not result.refused:
                messages = build_messages(question["question"], result.contexts)
                raw = complete(messages, temperature=0.0)
                answer = raw
                report = resolve_citations(answer, result.contexts)
                citations = [
                    {"index": item.index, "doc_id": item.doc_id, "quote": item.quote}
                    for item in report.citations
                ]
                coverage = round(report.coverage, 4)

            row["answer"] = answer[:300]
            row["citation_count"] = len(citations)
            row["citation_coverage"] = coverage
            row["expected_version_ok"] = (
                question.get("expected_version") is None
                or version_current == question["expected_version"]
            )

            if judge:
                row["judge_correctness"] = judge_answer(
                    question["question"], question["expected_answer"], answer
                )
                row["judge_faithfulness"] = judge_faithfulness(answer, texts)
            if deep_judge and answer:
                row["citation_support"] = citation_support(answer, result.contexts)
            rows.append(row)
    finally:
        ocr_service.close()
        # 清理临时 kb（含文档与向量）
        try:
            for kb_row in session.scalars(
                __import__("sqlalchemy", fromlist=["select"]).select(KnowledgeBase).where(
                    KnowledgeBase.name.in_([f"rag3-{engine}", "hidden"])
                )
            ).all():
                knowledge.delete_kb(session, kb_row.kb_id, kb_row.owner_id)
        except Exception:  # noqa: BLE001
            pass
        session.close()

    return {
        "run_id": f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{tag}",
        "started_at": started_at,
        "engine": engine,
        "git_rev": _git_rev(),
        "config": _config_snapshot(),
        "dataset": {"path": str(dataset_path), "sha256": _sha256(dataset_path), "synthetic": True},
        "questions": len(rows),
        "skipped": skipped,
        "rows": rows,
        "summary": summarize_retrieval(rows),
    }


def _judge_summary(rows: list[dict]) -> dict:
    correctness = [row["judge_correctness"]["score"] for row in rows if row.get("judge_correctness")]
    faithfulness = [row["judge_faithfulness"]["score"] for row in rows if row.get("judge_faithfulness")]
    support_rates = [
        row["citation_support"]["support_rate"]
        for row in rows
        if isinstance(row.get("citation_support"), dict)
        and row["citation_support"].get("support_rate") is not None
    ]
    return {
        "answer_correctness": round(sum(correctness) / len(correctness), 4) if correctness else "NO_DATA",
        "faithfulness": round(sum(faithfulness) / len(faithfulness), 4) if faithfulness else "NO_DATA",
        "citation_support_rate": (
            round(sum(support_rates) / len(support_rates), 4) if support_rates else "NO_DATA"
        ),
        "judged": len(correctness),
    }


def markdown_report(report: dict) -> str:
    summary = report["summary"]
    lines = [
        "# RAG 3.0 问题级评测报告（合成语料，synthetic=true）",
        "",
        f"运行：`{report['run_id']}` ｜ 引擎：{report['engine']} ｜ git：{report['git_rev']} ｜ "
        f"开始：{report['started_at']} ｜ 跳过：{len(report['skipped'])}",
        "",
        f"评测集 sha256：{report['dataset']['sha256']}（questions.json）",
        "",
        "## 检索指标（可回答问题）",
        "",
        "| 指标 | 值 |",
        "|---|---|",
    ]
    for key in ("recall_at_1", "recall_at_3", "recall_at_5", "recall_at_10",
                "precision_at_5", "ndcg_at_5", "mrr", "hit_rate",
                "answerable_hit_rate", "correct_refusal_rate"):
        lines.append(f"| {key} | {summary.get(key, 'NO_DATA')} |")

    judge = _judge_summary(report["rows"])
    lines += ["", "## 生成指标（LLM judge）", "", "| 指标 | 值 |", "|---|---|"]
    for key, value in judge.items():
        lines.append(f"| {key} | {value} |")

    from collections import Counter

    answerability_counts = dict(
        Counter(row.get("answerability", "") for row in report["rows"])
    )
    lines += ["", "## 可回答性分布", "", "```json", json.dumps(answerability_counts, ensure_ascii=False), "```"]

    lines += ["", "## 检索配置快照", "", "```json", json.dumps(report["config"], ensure_ascii=False, indent=2), "```"]

    lines += ["", "## 逐题明细", "", "| 类型 | 问题 | recall@5 | refused | judge |", "|---|---|---|---|---|"]
    for row in report["rows"]:
        judge_score = ""
        if row.get("judge_correctness"):
            judge_score = row["judge_correctness"]["score"]
        lines.append(
            f"| {row['question_type']} | {row['question'][:40]} | {row.get('recall_at_5', '—')} | "
            f"{row.get('refused')} | {judge_score} |"
        )
    lines.append("")
    lines.append("> ⚠️ 合成语料结论：只验证系统机械能力与回归，不代表真实企业文档效果。")
    return "\n".join(lines)





def _ingest_corpus(session, kb, owner_id, engine: str, ocr_service) -> list[str]:  # noqa: ANN001
    """把 12 份合成样本入库到指定 kb；返回跳过清单。"""
    skipped: list[str] = []
    for path in _sample_paths().values():
        kwargs = {}
        if path.suffix.lower() == ".pdf" and path.stem in {"noisy", "scan1"}:
            kwargs["ocr_service"] = ocr_service
        try:
            knowledge.ingest_document(
                session, kb, owner_id, path.name, path.read_bytes(),
                chunk_size=300, chunk_overlap=60,
                retrieval_mode="hybrid", engine=engine, **kwargs,
            )
        except Exception as exc:  # noqa: BLE001
            session.rollback()
            skipped.append(f"{path.name}: {type(exc).__name__}")
    return skipped



ABLATION_MATRIX: dict[str, list[str]] = {
    "A_dense_only": ["dense"],
    "B_sparse_only": ["sparse"],
    "C_bm25_only": ["bm25"],
    "D_dense+sparse": ["dense", "sparse"],
    "E_dense+bm25": ["dense", "bm25"],
    "F_sparse+bm25": ["sparse", "bm25"],
    "G_three-way": ["dense", "sparse", "bm25"],
}

RERANK_SWEEP = [5, 8, 12]


def run_ablation(*, engine: str = "layout", limit: int = 0) -> dict:
    """P1-1/P1-3：同一语料上跑召回消融矩阵（A–G）+ rerank top_n 扫描。

    只做检索层（不调 LLM 生成/judge），每配置复用同一 kb 语料，结果可比。
    """
    dataset = json.loads(QA_PATH.read_text(encoding="utf-8"))
    questions = [item for item in dataset["questions"] if item["answerable"] and item.get("retrieval_keys")]
    if limit:
        questions = questions[:limit]

    session = SessionLocal()
    tag = uuid.uuid4().hex[:8]
    owner = session.scalar(__import__("sqlalchemy", fromlist=["select"]).select(User).where(User.username == f"ab_{tag}"))
    if owner is None:
        owner = User(username=f"ab_{tag}", password_hash="x")
        session.add(owner)
        session.commit()
    kb = KnowledgeBase(kb_id=f"kb_ab_{tag}", name=f"ablation-{engine}", owner_id=owner.id)
    session.add(kb)
    session.commit()

    ocr_service = OcrService(RapidOcrProvider())
    try:
        for note in _ingest_corpus(session, kb, owner.id, engine, ocr_service):
            print("入库跳过：", note)

        doc_versions = active_versions_for_kbs(session, [kb.kb_id])
        ctx = UserContext(tenant_id=kb.tenant_id, kb_ids=[kb.kb_id])
        filters = QueryFilters(doc_versions=doc_versions)

        results: dict[str, dict] = {}

        def run_config(label: str, **retrieve_kwargs) -> dict:
            rows = []
            for question in questions:
                started = time.perf_counter()
                result = retrieve(question["question"], ctx, filters, **retrieve_kwargs)
                retrieval_ms = int((time.perf_counter() - started) * 1000)
                texts = [context.text for context in result.contexts]
                rows.append(
                    {
                        "question": question["question"],
                        "question_type": question["question_type"],
                        "recall_at_1": recall_at(texts, question["retrieval_keys"], 1),
                        "recall_at_5": recall_at(texts, question["retrieval_keys"], 5),
                        "precision_at_5": round(precision_at(texts, question["retrieval_keys"], 5), 4),
                        "ndcg_at_5": round(ndcg_at(texts, question["retrieval_keys"], 5), 4),
                        "mrr": round(mrr_at(texts, question["retrieval_keys"], 10), 4),
                        "retrieval_ms": retrieval_ms,
                    }
                )
            summary = summarize_retrieval(rows)
            by_type: dict[str, dict] = {}
            for row in rows:
                bucket = by_type.setdefault(row["question_type"], {"n": 0, "recall_at_5": 0})
                bucket["n"] += 1
                bucket["recall_at_5"] += int(row["recall_at_5"])
            results[label] = {
                "summary": summary,
                "by_type_recall5": {
                    name: f"{values['recall_at_5']}/{values['n']}"
                    for name, values in by_type.items()
                },
            }
            return results[label]

        for label, channels in ABLATION_MATRIX.items():
            run_config(label, channels=channels)

        for top_n in RERANK_SWEEP:
            run_config(f"G_rerank{top_n}", channels=ABLATION_MATRIX["G_three-way"], rerank_top_n=top_n)

        run_config("G_rrfk30", channels=ABLATION_MATRIX["G_three-way"], rrf_k=30)
        run_config("G_rrfk120", channels=ABLATION_MATRIX["G_three-way"], rrf_k=120)
    finally:
        ocr_service.close()
        session.close()

    return {
        "run_id": f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{tag}",
        "engine": engine,
        "git_rev": _git_rev(),
        "matrix": ABLATION_MATRIX,
        "results": results,
        "synthetic": True,
    }


def ablation_markdown(report: dict) -> str:
    lines = [
        "# 召回消融与参数实验报告（合成语料，synthetic=true）",
        "",
        f"运行：`{report['run_id']}` ｜ 引擎：{report['engine']} ｜ git：{report['git_rev']}",
        "",
        "| 配置 | Recall@1 | Recall@5 | Precision@5 | NDCG@5 | MRR | retrieval_ms |",
        "|---|---|---|---|---|---|---|",
    ]
    for label, data in report["results"].items():
        summary = data["summary"]
        lines.append(
            f"| {label} | {summary.get('recall_at_1')} | {summary.get('recall_at_5')} | "
            f"{summary.get('precision_at_5')} | {summary.get('ndcg_at_5')} | {summary.get('mrr')} | "
            f"{summary.get('retrieval_ms')} |"
        )
    lines += ["", "## 分问题类型 Recall@5", ""]
    for label, data in report["results"].items():
        lines.append(f"### {label}")
        lines.append("")
        lines.append(" | ".join(f"{name}={value}" for name, value in data["by_type_recall5"].items()))
        lines.append("")
    lines.append("> ⚠️ 合成语料结论，不代表真实企业文档效果。")
    return "\n".join(lines)




def run_multihop_compare(*, engine: str = "layout", limit: int = 0) -> dict:
    """P3-4：普通 RAG vs 多跳 RAG 的成本收益对照（同一语料同一题组）。

    只测检索层（Recall@5/MRR/耗时/额外检索次数）；生成层成本按
    "多跳会增加上下文长度 → prefill 增加" 定性说明，不做 LLM 计数。
    """
    dataset = json.loads(QA_PATH.read_text(encoding="utf-8"))
    questions = [item for item in dataset["questions"] if item["answerable"] and item.get("retrieval_keys")]
    if limit:
        questions = questions[:limit]

    from app.services.ingest.ocr import OcrService, RapidOcrProvider
    from app.services.retrieve.pipeline import retrieve_multi_hop

    session = SessionLocal()
    tag = uuid.uuid4().hex[:8]
    owner = session.scalar(__import__("sqlalchemy", fromlist=["select"]).select(User).where(User.username == f"mh_{tag}"))
    if owner is None:
        owner = User(username=f"mh_{tag}", password_hash="x")
        session.add(owner)
        session.commit()
    kb = KnowledgeBase(kb_id=f"kb_mh_{tag}", name=f"multihop-{engine}", owner_id=owner.id)
    session.add(kb)
    session.commit()

    ocr_service = OcrService(RapidOcrProvider())
    rows: list[dict] = []
    try:
        for note in _ingest_corpus(session, kb, owner.id, engine, ocr_service):
            print("入库跳过：", note)

        doc_versions = active_versions_for_kbs(session, [kb.kb_id])
        ctx = UserContext(tenant_id=kb.tenant_id, kb_ids=[kb.kb_id])
        filters = QueryFilters(doc_versions=doc_versions)

        for question in questions:
            started = time.perf_counter()
            plain = retrieve(question["question"], ctx, filters)
            plain_ms = int((time.perf_counter() - started) * 1000)
            plain_texts = [context.text for context in plain.contexts]

            started = time.perf_counter()
            hop = retrieve_multi_hop(
                question["question"], ctx, filters, max_rounds=2, char_budget=8000
            )
            hop_ms = int((time.perf_counter() - started) * 1000)
            hop_texts = [context.text for context in hop.contexts]

            rows.append(
                {
                    "question": question["question"],
                    "question_type": question["question_type"],
                    "plain_recall_at_5": recall_at(plain_texts, question["retrieval_keys"], 5),
                    "hop_recall_at_5": recall_at(hop_texts, question["retrieval_keys"], 5),
                    "plain_mrr": round(mrr_at(plain_texts, question["retrieval_keys"], 10), 4),
                    "hop_mrr": round(mrr_at(hop_texts, question["retrieval_keys"], 10), 4),
                    "plain_ms": plain_ms,
                    "hop_ms": hop_ms,
                    "hop_rounds": len(hop.hop_trace),
                    "hop_added": sum(item.get("added", 0) for item in hop.hop_trace),
                    "plain_contexts": len(plain_texts),
                    "hop_contexts": len(hop_texts),
                }
            )
    finally:
        ocr_service.close()
        session.close()

    def _mean(rows, key):
        values = [row[key] for row in rows if isinstance(row.get(key), (int, float))]
        return round(sum(values) / len(values), 4) if values else "NO_DATA"

    summary = {
        "questions": len(rows),
        "plain_recall_at_5": _mean(rows, "plain_recall_at_5"),
        "hop_recall_at_5": _mean(rows, "hop_recall_at_5"),
        "plain_mrr": _mean(rows, "plain_mrr"),
        "hop_mrr": _mean(rows, "hop_mrr"),
        "plain_ms": _mean(rows, "plain_ms"),
        "hop_ms": _mean(rows, "hop_ms"),
        "hop_rounds": _mean(rows, "hop_rounds"),
        "hop_added": _mean(rows, "hop_added"),
        "improved": sum(1 for row in rows if row["hop_recall_at_5"] > row["plain_recall_at_5"]),
        "degraded": sum(1 for row in rows if row["hop_recall_at_5"] < row["plain_recall_at_5"]),
    }
    return {
        "run_id": f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{tag}",
        "engine": engine,
        "git_rev": _git_rev(),
        "summary": summary,
        "rows": rows,
        "synthetic": True,
    }


def multihop_markdown(report: dict) -> str:
    summary = report["summary"]
    return "\n".join(
        [
            "# 普通 RAG vs 多跳 RAG 成本收益对照（合成语料，synthetic=true）",
            "",
            f"运行：`{report['run_id']}` ｜ 引擎：{report['engine']} ｜ git：{report['git_rev']}",
            "",
            "| 指标 | 普通 RAG | 多跳 RAG（max_rounds=2, budget=8000） |",
            "|---|---|---|",
            f"| Recall@5 | {summary['plain_recall_at_5']} | {summary['hop_recall_at_5']} |",
            f"| MRR | {summary['plain_mrr']} | {summary['hop_mrr']} |",
            f"| 检索耗时 | {summary['plain_ms']}ms | {summary['hop_ms']}ms |",
            f"| 多跳轮数 / 新增证据 | — | {summary['hop_rounds']} / {summary['hop_added']} |",
            f"| 提升 / 退化题数 | — | +{summary['improved']} / -{summary['degraded']} |",
            "",
            "> 多跳会显著增加 prefill 长度（上下文从 8 条可能涨到 12 条），",
            "> 生成耗时与 Token 成本随之上升；只有准确率收益能覆盖成本时才建议启用。",
        ]
    )



# RRF 权重网格（P1-2）：在 G 三路配置上只改权重，其余不变
WEIGHT_MATRIX: dict[str, dict[str, float]] = {
    "W_equal": {"dense": 1.0, "sparse": 1.0, "bm25": 1.0},
    "W_dense_heavy": {"dense": 2.0, "sparse": 0.5, "bm25": 0.5},
    "W_bm25_heavy": {"dense": 0.5, "sparse": 0.5, "bm25": 2.0},
    # 当前配置（dense 1.0 / sparse 0.8 / bm25 0.6）= G_three-way，已在消融矩阵里
}


def run_weight_matrix(*, engine: str = "layout", limit: int = 0) -> dict:
    """P1-2：RRF 权重网格实验（同语料同题组，只改权重）。"""
    dataset = json.loads(QA_PATH.read_text(encoding="utf-8"))
    questions = [item for item in dataset["questions"] if item["answerable"] and item.get("retrieval_keys")]
    if limit:
        questions = questions[:limit]

    session = SessionLocal()
    tag = uuid.uuid4().hex[:8]
    owner = session.scalar(__import__("sqlalchemy", fromlist=["select"]).select(User).where(User.username == f"wm_{tag}"))
    if owner is None:
        owner = User(username=f"wm_{tag}", password_hash="x")
        session.add(owner)
        session.commit()
    kb = KnowledgeBase(kb_id=f"kb_wm_{tag}", name=f"weights-{engine}", owner_id=owner.id)
    session.add(kb)
    session.commit()

    ocr_service = OcrService(RapidOcrProvider())
    results: dict[str, dict] = {}
    try:
        skipped = _ingest_corpus(session, kb, owner.id, engine, ocr_service)
        for note in skipped:
            print("入库跳过：", note)

        doc_versions = active_versions_for_kbs(session, [kb.kb_id])
        ctx = UserContext(tenant_id=kb.tenant_id, kb_ids=[kb.kb_id])
        filters = QueryFilters(doc_versions=doc_versions)

        for label, weights in WEIGHT_MATRIX.items():
            rows = []
            for question in questions:
                started = time.perf_counter()
                result = retrieve(question["question"], ctx, filters, channel_weights=weights)
                retrieval_ms = int((time.perf_counter() - started) * 1000)
                texts = [context.text for context in result.contexts]
                rows.append(
                    {
                        "question": question["question"],
                        "question_type": question["question_type"],
                        "recall_at_5": recall_at(texts, question["retrieval_keys"], 5),
                        "precision_at_5": round(precision_at(texts, question["retrieval_keys"], 5), 4),
                        "ndcg_at_5": round(ndcg_at(texts, question["retrieval_keys"], 5), 4),
                        "mrr": round(mrr_at(texts, question["retrieval_keys"], 10), 4),
                        "retrieval_ms": retrieval_ms,
                    }
                )
            results[label] = {"summary": summarize_retrieval(rows), "rows": rows}

        # 对照组：当前配置（不带覆盖）
        rows = []
        for question in questions:
            result = retrieve(question["question"], ctx, filters)
            texts = [context.text for context in result.contexts]
            rows.append(
                {
                    "question": question["question"],
                    "question_type": question["question_type"],
                    "recall_at_5": recall_at(texts, question["retrieval_keys"], 5),
                    "precision_at_5": round(precision_at(texts, question["retrieval_keys"], 5), 4),
                    "ndcg_at_5": round(ndcg_at(texts, question["retrieval_keys"], 5), 4),
                    "mrr": round(mrr_at(texts, question["retrieval_keys"], 10), 4),
                }
            )
        results["W_current"] = {"summary": summarize_retrieval(rows), "rows": rows}
    finally:
        ocr_service.close()
        session.close()

    return {
        "run_id": f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{tag}",
        "engine": engine,
        "git_rev": _git_rev(),
        "results": results,
        "synthetic": True,
    }


def weight_matrix_markdown(report: dict) -> str:
    lines = [
        "# RRF 权重网格实验报告（合成语料，synthetic=true）",
        "",
        f"运行：`{report['run_id']}` ｜ 引擎：{report['engine']} ｜ git：{report['git_rev']}",
        "",
        "| 配置 | Recall@5 | Precision@5 | NDCG@5 | MRR |",
        "|---|---|---|---|---|",
    ]
    for label, data in report["results"].items():
        summary = data["summary"]
        lines.append(
            f"| {label} | {summary.get('recall_at_5')} | {summary.get('precision_at_5')} | "
            f"{summary.get('ndcg_at_5')} | {summary.get('mrr')} |"
        )
    lines += ["", "> ⚠️ 合成语料（英文为主）结论；中文真实文档需重跑。", ""]
    return "\n".join(lines)


def run_multi_query_compare(*, engine: str = "layout", limit: int = 0, variants: int = 3) -> dict:
    """P1-4：Multi-Query 对比——LLM 生成 N 个改写体分别检索，合并去重后计指标。

    防实体丢失：合并池按 shingle 去重、按 rerank 分数排序；原始 query 也参与检索。
    """
    from app.services.generate.llm import complete as _complete

    dataset = json.loads(QA_PATH.read_text(encoding="utf-8"))
    questions = [item for item in dataset["questions"] if item["answerable"] and item.get("retrieval_keys")]
    if limit:
        questions = questions[:limit]

    session = SessionLocal()
    tag = uuid.uuid4().hex[:8]
    owner = session.scalar(__import__("sqlalchemy", fromlist=["select"]).select(User).where(User.username == f"mq_{tag}"))
    if owner is None:
        owner = User(username=f"mq_{tag}", password_hash="x")
        session.add(owner)
        session.commit()
    kb = KnowledgeBase(kb_id=f"kb_mq_{tag}", name=f"multiquery-{engine}", owner_id=owner.id)
    session.add(kb)
    session.commit()

    ocr_service = OcrService(RapidOcrProvider())
    rows: list[dict] = []
    llm_calls = 0
    try:
        skipped = _ingest_corpus(session, kb, owner.id, engine, ocr_service)
        for note in skipped:
            print("入库跳过：", note)

        doc_versions = active_versions_for_kbs(session, [kb.kb_id])
        ctx = UserContext(tenant_id=kb.tenant_id, kb_ids=[kb.kb_id])
        filters = QueryFilters(doc_versions=doc_versions)

        mq_prompt = (
            f"把下面的问题改写成 {variants} 个语义等价但措辞不同的检索问句"
            "（保留所有数值、实体、时间限定）。只输出 JSON 数组，不要其它内容。"
        )
        for question in questions:
            # 基线：原始单查询
            started = time.perf_counter()
            base = retrieve(question["question"], ctx, filters)
            base_ms = int((time.perf_counter() - started) * 1000)
            base_texts = [context.text for context in base.contexts]

            # Multi-Query：生成变体 → 各自检索 → 合并池
            variants_list: list[str] = []
            try:
                raw = _complete(
                    [{"role": "user", "content": f"{mq_prompt}\n\n问题：{question['question']}"}],
                    temperature=0.0, max_tokens=200,
                )
                llm_calls += 1
                match = __import__("re").search(r"\[[^\]]*\]", raw, __import__("re").DOTALL)
                if match:
                    parsed = json.loads(match.group(0))
                    variants_list = [str(item).strip() for item in parsed if str(item).strip()][:variants]
            except Exception:  # noqa: BLE001 - 改写失败降级为单查询
                pass

            started = time.perf_counter()
            pooled: list = []
            seen_texts: set[str] = set()
            for variant in [question["question"], *variants_list]:
                result = retrieve(variant, ctx, filters)
                for context in result.contexts:
                    key = "".join(context.text.split())[:80]
                    if key not in seen_texts:
                        seen_texts.add(key)
                        pooled.append(context)
            pooled.sort(key=lambda context: context.score, reverse=True)
            mq_ms = int((time.perf_counter() - started) * 1000)
            mq_texts = [context.text for context in pooled]

            rows.append(
                {
                    "question": question["question"],
                    "question_type": question["question_type"],
                    "variants": len(variants_list),
                    "base_recall_at_5": recall_at(base_texts, question["retrieval_keys"], 5),
                    "mq_recall_at_5": recall_at(mq_texts, question["retrieval_keys"], 5),
                    "base_mrr": round(mrr_at(base_texts, question["retrieval_keys"], 10), 4),
                    "mq_mrr": round(mrr_at(mq_texts, question["retrieval_keys"], 10), 4),
                    "base_ms": base_ms,
                    "mq_ms": mq_ms,
                }
            )
    finally:
        ocr_service.close()
        session.close()

    def _mean(rows, key):
        values = [row[key] for row in rows if isinstance(row.get(key), (int, float))]
        return round(sum(values) / len(values), 4) if values else "NO_DATA"

    summary = {
        "questions": len(rows),
        "base_recall_at_5": _mean(rows, "base_recall_at_5"),
        "mq_recall_at_5": _mean(rows, "mq_recall_at_5"),
        "base_mrr": _mean(rows, "base_mrr"),
        "mq_mrr": _mean(rows, "mq_mrr"),
        "base_ms": _mean(rows, "base_ms"),
        "mq_ms": _mean(rows, "mq_ms"),
        "llm_calls": llm_calls,
        "improved": sum(1 for row in rows if row["mq_recall_at_5"] > row["base_recall_at_5"]),
        "degraded": sum(1 for row in rows if row["mq_recall_at_5"] < row["base_recall_at_5"]),
    }
    return {
        "run_id": f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{tag}",
        "engine": engine,
        "git_rev": _git_rev(),
        "summary": summary,
        "rows": rows,
        "synthetic": True,
    }


def multiquery_markdown(report: dict) -> str:
    summary = report["summary"]
    return "\n".join(
        [
            "# Multi-Query 对比报告（合成语料，synthetic=true）",
            "",
            f"运行：`{report['run_id']}` ｜ 引擎：{report['engine']} ｜ git：{report['git_rev']} ｜ LLM 调用：{summary['llm_calls']}",
            "",
            "| 指标 | 单查询 | Multi-Query |",
            "|---|---|---|",
            f"| Recall@5 | {summary['base_recall_at_5']} | {summary['mq_recall_at_5']} |",
            f"| MRR | {summary['base_mrr']} | {summary['mq_mrr']} |",
            f"| 检索耗时 | {summary['base_ms']}ms | {summary['mq_ms']}ms |",
            f"| 提升 / 退化题数 | — | +{summary['improved']} / -{summary['degraded']} |",
            "",
            "> Multi-Query 每题多 1 次 LLM 改写调用 + N 次检索；实体/数值靠改写提示保留。",
        ]
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="RAG 3.0 问题级评测")
    parser.add_argument("--engine", default="layout")
    parser.add_argument("--judge", action="store_true", help="启用 LLM 裁判（真实 LLM 调用）")
    parser.add_argument("--deep-judge", action="store_true", help="逐条验证引用是否支持结论（更多 LLM 调用）")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--label", default="", help="运行标签（默认时间戳）")
    parser.add_argument("--ablation", action="store_true", help="跑召回消融矩阵 A–G + rerank/RRF 扫描（纯检索层）")
    parser.add_argument("--multi-hop", action="store_true", help="普通 vs 多跳 RAG 成本收益对照（纯检索层）")
    parser.add_argument("--weights", action="store_true", help="RRF 权重网格实验（纯检索层）")
    parser.add_argument("--multi-query", action="store_true", help="Multi-Query 对比（含 LLM 改写调用）")
    args = parser.parse_args(argv)

    if args.weights:
        report = run_weight_matrix(engine=args.engine, limit=args.limit)
        if args.label:
            report["run_id"] = f"{report['run_id']}_{args.label}"
        out_dir = ROOT / "logs" / "eval_runs" / report["run_id"]
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "weights.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        (out_dir / "weights.md").write_text(weight_matrix_markdown(report), encoding="utf-8")
        print(f"权重网格报告：{out_dir / 'weights.md'}")
        return 0

    if args.multi_query:
        report = run_multi_query_compare(engine=args.engine, limit=args.limit)
        if args.label:
            report["run_id"] = f"{report['run_id']}_{args.label}"
        out_dir = ROOT / "logs" / "eval_runs" / report["run_id"]
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "multiquery.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        (out_dir / "multiquery.md").write_text(multiquery_markdown(report), encoding="utf-8")
        print(f"Multi-Query 报告：{out_dir / 'multiquery.md'}")
        return 0

    if args.multi_hop:
        report = run_multihop_compare(engine=args.engine, limit=args.limit)
        if args.label:
            report["run_id"] = f"{report['run_id']}_{args.label}"
        out_dir = ROOT / "logs" / "eval_runs" / report["run_id"]
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "multihop.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (out_dir / "multihop.md").write_text(multihop_markdown(report), encoding="utf-8")
        print(f"多跳对照报告：{out_dir / 'multihop.md'}")
        return 0

    if args.ablation:
        report = run_ablation(engine=args.engine, limit=args.limit)
        if args.label:
            report["run_id"] = f"{report['run_id']}_{args.label}"
        out_dir = ROOT / "logs" / "eval_runs" / report["run_id"]
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "ablation.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (out_dir / "ablation.md").write_text(ablation_markdown(report), encoding="utf-8")
        print(f"消融报告：{out_dir / 'ablation.md'}")
        return 0

    report = run_qa_eval(
        engine=args.engine, judge=args.judge, deep_judge=args.deep_judge, limit=args.limit
    )
    if args.label:
        report["run_id"] = f"{report['run_id']}_{args.label}"

    out_dir = ROOT / "logs" / "eval_runs" / report["run_id"]
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out_dir / "report.md").write_text(markdown_report(report), encoding="utf-8")
    print(json.dumps({"run_id": report["run_id"], "summary": report["summary"],
                      "judge": _judge_summary(report["rows"])}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
