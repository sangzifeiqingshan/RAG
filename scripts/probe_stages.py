"""探针：把一次检索拆成 6 段计时，找出真正的耗时环节。"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.settings import get_settings  # noqa: E402
from app.services.generate.hop import plan_hop2  # noqa: E402
from app.services.generate.prompt import build_messages  # noqa: E402
from app.services.ingest.embedder import embed_query  # noqa: E402
from app.services.ingest.splitter import count_tokens  # noqa: E402
from app.services.retrieve.filters import UserContext, build_expr  # noqa: E402
from app.services.retrieve.fusion import rrf_fuse  # noqa: E402
from app.services.retrieve.pipeline import retrieve, retrieve_multi_hop  # noqa: E402
from app.services.retrieve.recall import HybridRecall, warmup_tokenizer  # noqa: E402
from app.services.retrieve.rerank import rerank  # noqa: E402

KB_ID = "kb_2d273784d4"
CTX = UserContext(tenant_id="t1", depts=[], levels=["public", "internal"], kb_ids=[KB_ID])
QUERIES = ["差旅住宿标准是多少", "绩效等级怎么划分", "试用期多久", "报销需要哪些材料"]


def timed(label: str, fn):
    started = time.perf_counter()
    value = fn()
    return value, round((time.perf_counter() - started) * 1000)


def stage_report(query: str) -> None:
    spec = get_settings().spec
    cfg = spec.retriever
    expr = build_expr(CTX, None)
    warmup_tokenizer()

    vector, t_embed = timed("embed", lambda: embed_query(query))
    recaller = HybridRecall()
    try:
        dense, t_dense = timed("dense", lambda: recaller.dense_search(vector["dense"], expr, 40))
        sparse, t_sparse = timed(
            "sparse", lambda: recaller.sparse_search(vector["sparse"], expr, 40)
        )
        bm25, t_bm25 = timed("bm25", lambda: recaller.bm25_search(query, expr, 40))
    finally:
        recaller.close()

    ranked = {
        "dense": [hit.chunk_id for hit in dense],
        "sparse": [hit.chunk_id for hit in sparse],
        "bm25": [hit.chunk_id for hit in bm25],
    }
    pools = {}
    for hits in (dense, sparse, bm25):
        for hit in hits:
            pools.setdefault(hit.chunk_id, hit)

    fused = rrf_fuse(ranked, weights={"dense": 1.0, "sparse": 0.8, "bm25": 0.6}, k=cfg.rrf_k)
    candidates = [pools[hit.chunk_id] for hit in fused[: cfg.top_k.fused] if hit.chunk_id in pools]
    reranked, t_rerank = timed(
        "rerank", lambda: rerank(query, candidates, top_n=spec.reranker.top_n)
    )

    first, t_total = timed("retrieve_total", lambda: retrieve(query, CTX))
    hops, t_hop = timed("hop", lambda: plan_hop2(query, first.contexts))
    multi, t_multi = timed("multi_hop", lambda: retrieve_multi_hop(query, CTX))

    messages = build_messages(query, multi.contexts, None, 5)
    prompt_tokens = sum(count_tokens(item["content"]) for item in messages)
    ctx_tokens = sum(count_tokens(item.text) for item in multi.contexts)

    print(f"\n== {query}")
    print(
        f"  embed={t_embed} dense={t_dense} sparse={t_sparse} bm25={t_bm25} "
        f"rerank={t_rerank} 合计={t_embed + t_dense + t_sparse + t_bm25 + t_rerank}"
    )
    print(f"  retrieve={t_total}ms  hop判定={t_hop}ms(子查询{len(hops)})  multi_hop={t_multi}ms")
    print(
        f"  上下文 {len(multi.contexts)} 段 / {ctx_tokens} tokens  →  prompt 约 {prompt_tokens} tokens"
    )
    if hops:
        print(f"  子查询：{hops}")


def main() -> None:
    for query in QUERIES:
        stage_report(query)


if __name__ == "__main__":
    main()
