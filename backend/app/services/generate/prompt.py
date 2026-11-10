"""中文提示词组装：系统约束、证据块、多轮历史。"""

from __future__ import annotations

from app.services.retrieve.pipeline import Context

SYSTEM_PROMPT = """你是企业知识库问答助手，只依据【证据】中的内容回答问题。

硬性规则：
1. 只能使用【证据】中的事实，禁止引入外部知识或自行推测。
2. 引用格式：每条结论结尾必须紧跟来源编号，格式为 [[1]]、[[2]]，编号必须来自【证据】。
3. 格式硬约束：每一个列表项、每一个独立结论，都必须在句号之前写上来源编号，形如"住宿上限为700元[[2]]。"。禁止把编号只写在整段末尾，禁止一段只标一次。
4. 【证据】不足以回答时，直接回复：当前知识库中没有找到足以回答该问题的内容。
5. 回答使用简体中文，结构清晰，先给结论再给依据，不要重复原文大段内容。
6. 不要提及"证据""上下文""prompt"等实现细节，直接陈述业务结论。"""

REFUSE_TEXT = "当前知识库中没有找到足以回答该问题的内容，请补充相关文档或调整提问方式。"

# 提示词要求模型拒答时输出上面这句话的核心部分（不含后缀提示语）
_REFUSE_MARKER = "当前知识库中没有找到足以回答该问题的内容"


def is_refusal(answer: str) -> bool:
    """判断回答是否为拒答话术，用于区分"证据不足拒答"与"引用不全"。"""
    return _REFUSE_MARKER in answer


def format_context_block(contexts: list[Context]) -> str:
    if not contexts:
        return "【证据】\n（空）"
    lines = ["【证据】"]
    for index, context in enumerate(contexts, start=1):
        lines.append(
            f"[{index}] 文档={context.doc_id} 页码={context.page_no} "
            f"相关度={context.score:.3f}\n{context.text}"
        )
    return "\n\n".join(lines)


def build_messages(
    query: str,
    contexts: list[Context],
    history: list[dict] | None = None,
    history_turns: int = 5,
) -> list[dict]:
    from app.services.generate.compress import compress_contexts

    messages: list[dict] = [{"role": "system", "content": SYSTEM_PROMPT}]

    if history and history_turns > 0:
        messages.extend(history[-history_turns * 2 :])

    # 多证据超 token 预算时先压缩，避免上下文溢出
    contexts = compress_contexts(contexts)

    messages.append(
        {
            "role": "user",
            "content": f"{format_context_block(contexts)}\n\n【问题】\n{query}",
        }
    )
    return messages


def build_rewrite_messages(query: str, history: list[dict] | None, history_turns: int = 5):
    system = (
        "你是查询重写器。根据对话历史，把用户的最新问题改写成一个不依赖上下文、"
        "可独立检索的完整问句。只输出改写后的问句，不要解释，不要加引号。"
        "如果最新问题本身已经完整，原样输出。"
    )
    messages: list[dict] = [{"role": "system", "content": system}]
    if history and history_turns > 0:
        messages.extend(history[-history_turns * 2 :])
    messages.append({"role": "user", "content": query})
    return messages
