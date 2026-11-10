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
) -> RetrievalResult:
    spec = get_settings().spec
    cfg = spec.retriever
    started = time.perf_counter()

    expr = build_expr(ctx, filters)
    warmup_tokenizer()

    # 检索模式由请求覆盖（知识库解析页可按文档选择稠密或混合），缺省取任务规格
    effective_mode = mode or cfg.mode
    use_sparse = effective_mode != "dense" and spec.embedding_model.sparse.enabled
    use_bm25 = effective_mode != "dense"

    own_recall = recall is None
    recaller = recall or HybridRecall()
    pools: dict[str, RecallHit] = {}
    ranked: dict[str, list[str]] = {}
    degraded: list[str] = []

    try:
        vector = embed_query(query)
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
    fused = rrf_fuse(ranked, weights=weights, k=cfg.rrf_k)

    if not fused:
        return RetrievalResult(
            degraded=degraded,
            refused=True,
            refuse_reason="知识库中没有检索到相关内容",
            elapsed_ms=int((time.perf_counter() - started) * 1000),
        )

    candidates = _dedupe_candidates(fused[: cfg.top_k.fused], pools)
    reranked = rerank(query, candidates, top_n=spec.reranker.top_n)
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

    return RetrievalResult(
        contexts=cap_by_score(dedupe_contexts(contexts), cfg.top_k.final),
        fused_count=len(fused),
        rerank_top1=top1,
        degraded=degraded,
        elapsed_ms=int((time.perf_counter() - started) * 1000),
    )


def retrieve_multi_hop(
    query: str,
    ctx: UserContext,
    filters: QueryFilters | None = None,
    mode: str | None = None,
) -> RetrievalResult:
    """多跳检索：首轮检索后，按需对子查询二次检索并合并上下文。

    规格书 2.3：`plan_hop2` 判定是否需二次检索（0–2 条子查询）；二次检索
    全空则终止多跳，回退首轮结果。合并后按 parent_id 去重，保留首轮证据的
    编号稳定（首轮在前）。
    """
    first = retrieve(query, ctx, filters, mode=mode)
    if first.refused or not first.contexts:
        return first

    try:
        from app.services.generate.hop import plan_hop2

        sub_queries = plan_hop2(query, first.contexts)
    except Exception:  # noqa: BLE001 - 判定失败降级为不多跳
        sub_queries = []

    if not sub_queries:
        return first

    seen = {item.parent_id for item in first.contexts}
    merged: list[Context] = list(first.contexts)
    for sub in sub_queries:
        extra = retrieve(sub, ctx, filters, mode=mode)
        for item in extra.contexts:
            if item.parent_id not in seen:
                seen.add(item.parent_id)
                merged.append(item)

    # 合并后可能到 12 段、上万 token，而最终只会用 final 条（预算还会再截一次）。
    # 先按文本去重、再按分数收敛到 final，避免把注定被丢掉的内容送进压缩环节。
    merged = dedupe_contexts(merged)
    merged = cap_by_score(merged, get_settings().spec.retriever.top_k.final)

    first.contexts = merged
    return first
