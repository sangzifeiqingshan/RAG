"""拒答阈值标定 v2：加入共享实体的难负例，验证阈值下界是否安全。

难负例 = 与语料共享专有名词（milvus/fastapi/vue/mysql），但语料里没有答案的问题。
这类问题必须被拒答，否则阈值不能压低。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.settings import get_settings  # noqa: E402
from app.services.ingest.embedder import embed_query  # noqa: E402
from app.services.retrieve.filters import UserContext, build_expr  # noqa: E402
from app.services.retrieve.recall import HybridRecall  # noqa: E402
from app.services.retrieve.rerank import rerank  # noqa: E402

IN_DOMAIN = [
    "系统的向量库用的是什么",
    "项目评分规则包含哪几个维度",
    "用户注册需要填写哪些字段",
    "对话页面支持哪些功能",
    "大模型用的是什么",
    "前端用什么框架开发",
    "文档解析支持哪些格式",
    "后端用什么框架开发",
    "历史对话轮数默认是多少",
    "登录页需要几个字段",
    "验证码是怎么实现的",
    "知识库解析页面要配置哪些参数",
    "对话session可以删除吗",
    "项目包含哪几个部分",
    "推理参数包括哪些",
]

# 共享实体的难负例：名词命中，但语料无答案
HARD_NEGATIVE = [
    "milvus的索引类型有哪些",
    "milvus支持哪几种距离度量",
    "fastapi的依赖注入怎么用",
    "fastapi怎么做限流",
    "vue3的组合式API怎么写",
    "vue的响应式原理是什么",
    "mysql的索引原理",
    "mysql主从复制怎么配置",
    "qwen-max的上下文窗口多大",
    "qwen-max的计费标准",
    "redis的持久化方式有哪些",
    "docker-compose怎么设置健康检查",
]

EASY_NEGATIVE = [
    "今天北京天气怎么样",
    "如何做红烧肉",
    "请写一首关于春天的诗",
    "公司年假有几天",
    "推荐几本好看的小说",
]


def main() -> None:
    spec = get_settings().spec
    ctx = UserContext(tenant_id="t1", depts=[], levels=["public", "internal"], kb_ids=[])
    expr = build_expr(ctx, None)
    recaller = HybridRecall()

    def top1(query: str) -> tuple[float, str]:
        vector = embed_query(query)
        dense = recaller.dense_search(vector["dense"], expr, spec.retriever.top_k.dense)
        bm25 = recaller.bm25_search(query, expr, spec.retriever.top_k.bm25)
        pools = {h.chunk_id: h for h in dense}
        for hit in bm25:
            pools.setdefault(hit.chunk_id, hit)
        seen: list[str] = []
        for hit in list(dense) + list(bm25):
            if hit.chunk_id not in seen:
                seen.append(hit.chunk_id)
        candidates = [pools[cid] for cid in seen[: spec.retriever.top_k.fused]]
        reranked = rerank(query, candidates, top_n=spec.reranker.top_n)
        return (reranked[0].score if reranked else 0.0), (reranked[0].chunk_id if reranked else "-")

    print(f"\n{'组':<10}{'query':<26}{'rerank':>8}  top1_chunk")
    print("-" * 72)
    groups = {
        "IN": IN_DOMAIN,
        "HARD_NEG": HARD_NEGATIVE,
        "EASY_NEG": EASY_NEGATIVE,
    }
    summary: dict[str, list[float]] = {}
    for label, queries in groups.items():
        vals = []
        for q in queries:
            s, cid = top1(q)
            vals.append(s)
            print(f"{label:<10}{q:<26}{s:>8.3f}  {cid}")
        summary[label] = sorted(vals)
        print()

    recaller.close()

    print("=" * 72)
    for label, vals in summary.items():
        print(
            f"{label:<10} min={vals[0]:.3f}  p25={vals[len(vals) // 4]:.3f}  "
            f"med={vals[len(vals) // 2]:.3f}  max={vals[-1]:.3f}"
        )
    in_min = summary["IN"][0]
    neg_max = max(summary["HARD_NEGATIVE"][-1], summary["EASY_NEG"][-1])
    print(
        f"\n域内最低 {in_min:.3f} | 域外最高 {neg_max:.3f} | 空档倍数 {in_min / max(neg_max, 1e-6):.1f}x"
    )


if __name__ == "__main__":
    main()
