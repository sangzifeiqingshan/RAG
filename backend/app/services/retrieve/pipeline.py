"""检索编排：查询向量化 → 三路召回 → RRF → 重排 → 父块回填 → 拒答判定。"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from app.core.settings import get_settings
from app.services.ingest.embedder import embed_query
from app.services.ingest.parent_store import load_parents
from app.services.retrieve.filters import QueryFilters, UserContext, build_expr
from app.services.retrieve.fusion import FusedHit, rrf_fuse
from app.services.retrieve.recall import HybridRecall, RecallHit, warmup_tokenizer
from app.services.retrieve.rerank import rerank


@dataclass(slots=True)
class Context:
    parent_id: str
    doc_id: str
    page_no: int
    text: str
    score: float
    char_start: int
    char_end: int
    child_ids: list[str] = field(default_factory=list)


@dataclass(slots=True)
class RetrievalResult:
    contexts: list[Context] = field(default_factory=list)
    fused_count: int = 0
    rerank_top1: float = 0.0
    degraded: list[str] = field(default_factory=list)
    refused: bool = False
    refuse_reason: str = ""
    elapsed_ms: int = 0
    # P2 可回答性分类：no_evidence / weak_evidence / ok（规则见 answer_eval）
    answerability: str = ""
    # P3 多跳逐轮追踪：[{round, query, added, merged_chars}]
    hop_trace: list[dict] = field(default_factory=list)


def _dedupe_candidates(fused: list[FusedHit], pools: dict[str, RecallHit]) -> list[RecallHit]:
    ordered: list[RecallHit] = []
    for hit in fused:
        candidate = pools.get(hit.chunk_id)
        if candidate is not None:
            ordered.append(candidate)
    return ordered


# 多跳二次检索的子查询常常只是原问句的同义改写，召回的是**内容高度重叠但 parent_id
# 不同**的段落。按 parent_id 去重拦不住它们，结果是 prompt 里塞进好几段近乎一样的文字，
# 既拖慢 prefill，又挤掉真正有用的证据。这里按字符 3-gram 的 Jaccard 相似度去重。
_SHINGLE = 3
DUP_RATIO = 0.85


def _shingles(text: str) -> set[str]:
    clean = "".join(text.split())
    if len(clean) <= _SHINGLE:
        return {clean} if clean else set()
    return {clean[index : index + _SHINGLE] for index in range(len(clean) - _SHINGLE + 1)}


def dedupe_contexts(contexts: list[Context]) -> list[Context]:
    """丢掉与已保留段落高度重复的上下文，保留先出现（即分数更高）的那条。"""
    kept: list[Context] = []
    seen: list[set[str]] = []
    for item in contexts:
        grams = _shingles(item.text)
        if grams and any(
            len(grams & prev) / max(1, len(grams | prev)) >= DUP_RATIO for prev in seen
        ):
            continue
        seen.append(grams)
        kept.append(item)
    return kept


def cap_by_score(contexts: list[Context], limit: int) -> list[Context]:
    """按分数保留前 limit 条，但返回时维持原有顺序（引用编号才稳定）。"""
    if limit <= 0 or len(contexts) <= limit:
        return contexts
    top = sorted(contexts, key=lambda item: item.score, reverse=True)[:limit]
    keep = {id(item) for item in top}
    return [item for item in contexts if id(item) in keep]


def retrieve(
    query: str,
    ctx: UserContext,
    filters: QueryFilters | None = None,
    recall: HybridRecall | None = None,
    mode: str | None = None,
    *,
    channels: list[str] | None = None,
    rrf_k: int | None = None,
    channel_weights: dict[str, float] | None = None,
    rerank_top_n: int | None = None,
) -> RetrievalResult:
    spec = get_settings().spec
    cfg = spec.retriever
    started = time.perf_counter()

    expr = build_expr(ctx, filters)
    warmup_tokenizer()

    # 检索模式由请求覆盖（知识库解析页可按文档选择稠密或混合），缺省取任务规格。
    # P1 实验：channels 显式指定启用哪些召回通道（消融实验用，默认 None=按 mode）。
    effective_mode = mode or cfg.mode
    requested = channels or (
        ["dense"] if effective_mode == "dense" else ["dense", "sparse", "bm25"]
    )
    use_sparse = "sparse" in requested and spec.embedding_model.sparse.enabled
    use_bm25 = "bm25" in requested

    own_recall = recall is None
    recaller = recall or HybridRecall()
    pools: dict[str, RecallHit] = {}
    ranked: dict[str, list[str]] = {}
    degraded: list[str] = []

    try:
        vector = embed_query(query)
        if "dense" in requested:
            try:
                dense_hits = recaller.dense_search(vector["dense"], expr, cfg.top_k.dense)
                for hit in dense_hits:
                    pools.setdefault(hit.chunk_id, hit)
                ranked["dense"] = [hit.chunk_id for hit in dense_hits]
            except Exception:  # noqa: BLE001
                degraded.append("dense")

        if use_sparse:
            try:
                sparse_hits = recaller.sparse_search(vector["sparse"], expr, cfg.top_k.sparse)
                for hit in sparse_hits:
                    pools.setdefault(hit.chunk_id, hit)
                ranked["sparse"] = [hit.chunk_id for hit in sparse_hits]
            except Exception:  # noqa: BLE001
                degraded.append("sparse")

        if use_bm25:
            try:
                bm25_hits = recaller.bm25_search(query, expr, cfg.top_k.bm25)
                for hit in bm25_hits:
                    pools.setdefault(hit.chunk_id, hit)
                ranked["bm25"] = [hit.chunk_id for hit in bm25_hits]
            except Exception:  # noqa: BLE001
                degraded.append("bm25")
    finally:
        if own_recall:
            recaller.close()

    weights = {
        "dense": cfg.weights.dense,
        "sparse": cfg.weights.sparse,
        "bm25": cfg.weights.bm25,
    }
    if channel_weights:
        weights = {**weights, **channel_weights}
    fused = rrf_fuse(ranked, weights=weights, k=rrf_k or cfg.rrf_k)

    if not fused:
        return RetrievalResult(
            degraded=degraded,
            refused=True,
            refuse_reason="知识库中没有检索到相关内容",
            answerability="no_evidence",
            elapsed_ms=int((time.perf_counter() - started) * 1000),
        )

    candidates = _dedupe_candidates(fused[: cfg.top_k.fused], pools)
    reranked = rerank(query, candidates, top_n=rerank_top_n or spec.reranker.top_n)
    top1 = reranked[0].score if reranked else 0.0

    # 检索层只做"空召回保护"：拦住与语料完全无关的问题。
    # 可答性判定不在这一层——共享实体的不可答问题（如"milvus 支持哪几种距离度量"）
    # 与域内问题重排分数重叠，无法用阈值区分，交给生成层按证据充分性判定。
    if top1 < spec.reranker.score_threshold:
        return RetrievalResult(
            fused_count=len(fused),
            rerank_top1=top1,
            degraded=degraded,
            refused=True,
            refuse_reason="知识库中没有检索到相关内容",
            answerability="no_evidence",
            elapsed_ms=int((time.perf_counter() - started) * 1000),
        )

    parent_ids = [hit.parent_id for hit in reranked if hit.parent_id]
    parents = load_parents(list(dict.fromkeys(parent_ids)))

    contexts: list[Context] = []
    for hit in reranked:
        parent = parents.get(hit.parent_id)
        if parent is None:
            contexts.append(
                Context(
                    parent_id=hit.parent_id or hit.chunk_id,
                    doc_id=hit.doc_id,
                    page_no=hit.page_no,
                    text=hit.text,
                    score=hit.score,
                    char_start=0,
                    char_end=len(hit.text),
                    child_ids=[hit.chunk_id],
                )
            )
            continue

        existing = next((item for item in contexts if item.parent_id == parent.parent_id), None)
        if existing is not None:
            existing.child_ids.append(hit.chunk_id)
            existing.score = max(existing.score, hit.score)
            continue

        contexts.append(
            Context(
                parent_id=parent.parent_id,
                doc_id=parent.doc_id,
                page_no=parent.page_no,
                text=parent.text,
                score=hit.score,
                char_start=parent.char_start,
                char_end=parent.char_end,
                child_ids=[hit.chunk_id],
            )
        )

    final_contexts = cap_by_score(dedupe_contexts(contexts), cfg.top_k.final)

    # P2 可回答性分类（规则）：no_evidence / weak_evidence / ok
    if not final_contexts:
        answerability = "no_evidence"
    elif len(final_contexts) < 2 or top1 < 0.15:
        answerability = "weak_evidence"
    else:
        answerability = "ok"

    return RetrievalResult(
        contexts=final_contexts,
        fused_count=len(fused),
        rerank_top1=top1,
        degraded=degraded,
        answerability=answerability,
        elapsed_ms=int((time.perf_counter() - started) * 1000),
    )


def retrieve_multi_hop(
    query: str,
    ctx: UserContext,
    filters: QueryFilters | None = None,
    mode: str | None = None,
    *,
    max_rounds: int | None = None,
    char_budget: int | None = None,
) -> RetrievalResult:
    """多跳检索（P3 护栏版）。

    护栏：
    - `max_rounds`：额外检索轮数上限（None=1，保持现行为）；
    - `char_budget`：合并证据的字符预算，超限即停止追加；
    - **循环检测**：已执行过的子查询（规范化后）不再执行；
    - **逐轮追踪**：`result.hop_trace` 记录每轮子查询与新增上下文数。
    """
    first = retrieve(query, ctx, filters, mode=mode)
    if first.refused or not first.contexts:
        return first

    rounds_left = max_rounds if max_rounds is not None else 1
    seen = {item.parent_id for item in first.contexts}
    merged = list(first.contexts)
    executed: set[str] = set()
    trace: list[dict] = []

    while rounds_left > 0:
        rounds_left -= 1
        try:
            from app.services.generate.hop import plan_hop2

            sub_queries = plan_hop2(query, merged)
        except Exception:  # noqa: BLE001 - 判定失败降级为不多跳
            sub_queries = []

        # 循环检测：跳过已执行过的子查询
        new_subs = []
        for sub in sub_queries:
            key = "".join(sub.split()).lower()
            if key and key not in executed:
                executed.add(key)
                new_subs.append(sub)
        if not new_subs:
            break

        added = 0
        for sub in new_subs:
            extra = retrieve(sub, ctx, filters, mode=mode)
            for item in extra.contexts:
                if item.parent_id not in seen:
                    seen.add(item.parent_id)
                    merged.append(item)
                    added += 1
        trace.append(
            {
                "round": len(trace) + 1,
                "sub_queries": new_subs,
                "added": added,
                "merged_chars": sum(len(item.text) for item in merged),
            }
        )

        # Token 预算：合并证据超限即停止
        if char_budget is not None:
            merged_chars = sum(len(item.text) for item in merged)
            if merged_chars > char_budget:
                trace.append({"round": "budget_stop", "merged_chars": merged_chars})
                break

    merged = dedupe_contexts(merged)
    merged = cap_by_score(merged, get_settings().spec.retriever.top_k.final)

    first.contexts = merged
    first.hop_trace = trace
    return first


