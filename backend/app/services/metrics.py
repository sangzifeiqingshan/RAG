"""运行指标：事件写入与聚合。

写入走独立会话并吞掉所有异常——指标是旁路能力，绝不能因为它挂掉而
影响正在流式输出的回答。聚合侧按天分桶，量级在万级以内直接拉回内存算
分位数，比在 SQL 里拼窗口函数更简单，也便于单测。
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

from sqlalchemy import select

from app.core.db import open_session
from app.core.logging import get_logger
from app.models.metrics import QaEvent

log = get_logger("services.metrics")

SOURCES = ("rag", "faq", "cache", "general", "chitchat", "refuse")
# 不经过大模型的通道：缓存与人工审核问答对
FAST_SOURCES = {"cache", "faq"}
MAX_ROWS = 50_000
TOP_QUESTION_LIMIT = 8


def record(
    *,
    user_id: int,
    question: str,
    answer_from: str,
    intent: str = "",
    session_id: str | None = None,
    kb_ids: list[str] | None = None,
    retrieval_ms: int = 0,
    first_token_ms: int = 0,
    total_ms: int = 0,
    context_count: int = 0,
    rerank_top1: float = 0.0,
    coverage: float = 0.0,
    refused: bool = False,
    refused_by: str = "",
    unsourced: bool = False,
    token_count: int = 0,
    citation_count: int = 0,
    answerability: str = "",
    hop_rounds: int = 0,
) -> None:
    """记录一次问答事件。任何异常都只记日志，不向上抛。"""
    try:
        with open_session() as db:
            db.add(
                QaEvent(
                    user_id=user_id,
                    session_id=session_id,
                    question=(question or "")[:512],
                    answer_from=answer_from,
                    intent=intent or "",
                    kb_ids=json.dumps(kb_ids or [], ensure_ascii=False),
                    retrieval_ms=max(0, int(retrieval_ms)),
                    first_token_ms=max(0, int(first_token_ms)),
                    total_ms=max(0, int(total_ms)),
                    context_count=max(0, int(context_count)),
                    rerank_top1=float(rerank_top1),
                    coverage=float(coverage),
                    refused=bool(refused),
                    refused_by=refused_by or "",
                    unsourced=bool(unsourced),
                    token_count=max(0, int(token_count)),
                    citation_count=max(0, int(citation_count)),
                    answerability=(answerability or "")[:16],
                    hop_rounds=max(0, int(hop_rounds)),
                )
            )
            db.commit()
    except Exception:  # noqa: BLE001 - 指标写入失败不影响主链路
        log.exception("指标写入失败 answer_from={}", answer_from)


def percentile(values: list[int], q: float) -> int:
    """线性插值分位数；空列表返回 0。"""
    if not values:
        return 0
    ordered = sorted(values)
    if len(ordered) == 1:
        return int(ordered[0])
    pos = (len(ordered) - 1) * q
    low = int(pos)
    high = min(low + 1, len(ordered) - 1)
    frac = pos - low
    return int(round(ordered[low] * (1 - frac) + ordered[high] * frac))


def _ratio(part: int, total: int) -> float:
    return round(part / total, 4) if total else 0.0


def _latency(values: list[int]) -> dict[str, int]:
    if not values:
        return {"avg": 0, "p50": 0, "p95": 0}
    return {
        "avg": int(round(sum(values) / len(values))),
        "p50": percentile(values, 0.5),
        "p95": percentile(values, 0.95),
    }


def _load_rows(session, user_id: int, days: int) -> tuple[list[QaEvent], int, date]:
    """取时间窗内的事件；days 收敛到 1..90，避免一次拉太多。"""
    days = max(1, min(days, 90))
    since_day = date.today() - timedelta(days=days - 1)
    since = datetime.combine(since_day, datetime.min.time())
    rows = list(
        session.scalars(
            select(QaEvent)
            .where(QaEvent.user_id == user_id, QaEvent.created_at >= since)
            .order_by(QaEvent.created_at)
            .limit(MAX_ROWS)
        )
    )
    return rows, days, since_day


def _kb_ids(row: QaEvent) -> list[str]:
    """一次问答可能挂多个知识库；解析失败按无归属处理，不抛异常。"""
    try:
        data = json.loads(row.kb_ids or "[]")
    except (json.JSONDecodeError, TypeError):
        return []
    if not isinstance(data, list):
        return []
    return list(dict.fromkeys(str(item) for item in data if item))


def summary(session, user_id: int, days: int = 7) -> dict:
    """聚合最近 N 天（含今天）的指标。"""
    rows, days, since_day = _load_rows(session, user_id, days)

    total = len(rows)
    refused = sum(1 for row in rows if row.refused)
    unsourced = sum(1 for row in rows if row.unsourced)
    fast = sum(1 for row in rows if row.answer_from in FAST_SOURCES)
    coverage_values = [row.coverage for row in rows if row.coverage > 0]

    counter = Counter(row.answer_from for row in rows)
    by_source = [
        {
            "source": source,
            "count": counter.get(source, 0),
            "ratio": _ratio(counter.get(source, 0), total),
        }
        for source in SOURCES
        if counter.get(source, 0) > 0
    ]

    buckets: dict[str, dict[str, int]] = defaultdict(lambda: {"total": 0, "refused": 0, "fast": 0})
    for row in rows:
        key = row.created_at.date().isoformat()
        buckets[key]["total"] += 1
        if row.refused:
            buckets[key]["refused"] += 1
        if row.answer_from in FAST_SOURCES:
            buckets[key]["fast"] += 1

    daily = []
    for offset in range(days):
        key = (since_day + timedelta(days=offset)).isoformat()
        point = buckets.get(key, {"total": 0, "refused": 0, "fast": 0})
        daily.append(
            {
                "date": key,
                "total": point["total"],
                "refused": point["refused"],
                "fast": point["fast"],
            }
        )

    questions = Counter(row.question.strip() for row in rows if row.question.strip())
    top_questions = [
        {"question": text, "count": count}
        for text, count in questions.most_common(TOP_QUESTION_LIMIT)
    ]

    # 走了大模型且正常作答的问题：说明问答对没覆盖，是补 FAQ 的候选
    rag_questions = Counter(
        row.question.strip()
        for row in rows
        if row.question.strip() and row.answer_from == "rag" and not row.refused
    )
    faq_candidates = [
        {"question": text, "count": count}
        for text, count in rag_questions.most_common(TOP_QUESTION_LIMIT)
    ]

    return {
        "days": days,
        "total": total,
        "refused": refused,
        "refusal_rate": _ratio(refused, total),
        "unsourced": unsourced,
        "unsourced_rate": _ratio(unsourced, total),
        "fast_hits": fast,
        "fast_ratio": _ratio(fast, total),
        "faq_hits": counter.get("faq", 0),
        "cache_hits": counter.get("cache", 0),
        "faq_candidates": faq_candidates,
        "avg_coverage": round(sum(coverage_values) / len(coverage_values), 4)
        if coverage_values
        else 0.0,
        "latency": _latency([row.total_ms for row in rows]),
        "retrieval_latency": _latency([row.retrieval_ms for row in rows if row.retrieval_ms > 0]),
        # 首字与总耗时要分开看：首字慢是 prefill/排队问题，总耗时慢是出字慢，
        # 两者的优化手段完全不同（前者砍上下文与请求数，后者换模型或压字数）。
        "first_token_latency": _latency(
            [row.first_token_ms for row in rows if row.first_token_ms > 0]
        ),
        "by_source": by_source,
        "daily": daily,
        "top_questions": top_questions,
    }


def kb_breakdown(session, user_id: int, days: int = 7) -> list[dict]:
    """按知识库拆分。一次问答挂多个库时，每个库各计一次。"""
    rows, days, _ = _load_rows(session, user_id, days)

    agg: dict[str, dict] = {}
    for row in rows:
        for kb_id in _kb_ids(row):
            item = agg.setdefault(
                kb_id,
                {"total": 0, "faq": 0, "cache": 0, "rag": 0, "refused": 0, "cov": [], "lat": []},
            )
            item["total"] += 1
            if row.answer_from in {"faq", "cache", "rag"}:
                item[row.answer_from] += 1
            if row.refused:
                item["refused"] += 1
            if row.coverage > 0:
                item["cov"].append(row.coverage)
            if row.total_ms > 0:
                item["lat"].append(row.total_ms)

    names: dict[str, str] = {}
    if agg:
        from app.models.kb import KnowledgeBase

        names = dict(
            session.execute(
                select(KnowledgeBase.kb_id, KnowledgeBase.name).where(
                    KnowledgeBase.kb_id.in_(list(agg))
                )
            ).all()
        )

    result = []
    for kb_id, item in agg.items():
        cov = item["cov"]
        result.append(
            {
                "kb_id": kb_id,
                "kb_name": names.get(kb_id, kb_id),
                "total": item["total"],
                "faq_hits": item["faq"],
                "cache_hits": item["cache"],
                "rag_hits": item["rag"],
                "faq_ratio": _ratio(item["faq"], item["total"]),
                "refused": item["refused"],
                "refusal_rate": _ratio(item["refused"], item["total"]),
                "avg_coverage": round(sum(cov) / len(cov), 4) if cov else 0.0,
                "latency": _latency(item["lat"]),
            }
        )
    result.sort(key=lambda row: row["total"], reverse=True)
    return result
