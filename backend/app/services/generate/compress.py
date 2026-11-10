"""上下文压缩：在多证据超 token 预算时，按重排分数分级截断。

规格书 6.2 回退矩阵约定：
  - 压缩后仍 > context_token_budget → 按 rerank_score 降序截断，最少保留 2 条 parent
  - 压缩异常 → 按 rerank_score 降序截断至预算

LLMLingua 软压缩是可选增强：安装时才启用（ratio 0.5），否则直接走
「按分数截断」这条硬性、无外部依赖的兜底路径。二者对上层透明，都返回
被裁减后的上下文列表。
"""

from __future__ import annotations

from app.core.settings import get_settings
from app.services.ingest.splitter import count_tokens
from app.services.retrieve.pipeline import Context

# 最少保留的证据条数，低于此数时宁可超预算也不丢弃（规格书 6.2）
MIN_KEEP = 2

# 软压缩比例（规格书 2.3：LLMLingua ratio 0.5）
SOFT_RATIO = 0.5


def total_tokens(contexts: list[Context]) -> int:
    return sum(count_tokens(item.text) for item in contexts)


def _truncate_by_score(contexts: list[Context], budget: int) -> list[Context]:
    """按 rerank_score 降序保留，直到落入预算；最少保留 MIN_KEEP 条。"""
    ordered = sorted(contexts, key=lambda item: item.score, reverse=True)
    kept: list[Context] = []
    used = 0
    for item in ordered:
        cost = count_tokens(item.text)
        if kept and used + cost > budget:
            continue
        kept.append(item)
        used += cost
    # 至少保留 MIN_KEEP 条，即便超预算
    if len(kept) < MIN_KEEP:
        kept = ordered[:MIN_KEEP]
    # 恢复原始顺序，保证引用编号稳定
    by_id = {id(item): item for item in kept}
    return [item for item in contexts if id(item) in by_id]


def _soft_compress(contexts: list[Context], budget: int) -> list[Context]:
    """LLMLingua 软压缩。未安装或失败时原样返回，交由上层硬截断。"""
    try:
        from llmlingua import PromptCompressor  # type: ignore
    except ImportError:
        return contexts

    try:
        compressor = PromptCompressor()
        texts = [item.text for item in contexts]
        compressed = compressor.compress_prompt(
            texts,
            rate=SOFT_RATIO,
            force_tokens=["\n", "。"],
        )
        if not compressed:
            return contexts
        results: list[Context] = []
        for item, text in zip(contexts, compressed, strict=False):
            results.append(
                Context(
                    parent_id=item.parent_id,
                    doc_id=item.doc_id,
                    page_no=item.page_no,
                    text=text,
                    score=item.score,
                    char_start=item.char_start,
                    char_end=item.char_end,
                    child_ids=item.child_ids,
                )
            )
        return results
    except Exception:  # noqa: BLE001 - 软压缩失败回退原文本
        return contexts


def compress_contexts(contexts: list[Context], budget: int | None = None) -> list[Context]:
    """把多证据上下文压缩到 token 预算内。

    流程：软压缩（可选）→ 仍超预算则按重排分数硬截断。
    `budget` 缺省取 `generator.context_token_budget`。
    """
    if not contexts:
        return []

    cfg = get_settings().spec.generator
    effective_budget = budget if budget is not None else cfg.context_token_budget

    if total_tokens(contexts) <= effective_budget:
        return contexts

    compressed = _soft_compress(contexts, effective_budget)
    if total_tokens(compressed) <= effective_budget:
        return compressed

    return _truncate_by_score(compressed, effective_budget)
