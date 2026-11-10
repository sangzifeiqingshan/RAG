"""提示词组装单元测试。"""

from __future__ import annotations

from app.services.generate.prompt import (
    REFUSE_TEXT,
    SYSTEM_PROMPT,
    build_messages,
    build_rewrite_messages,
    format_context_block,
    is_refusal,
)
from app.services.retrieve.pipeline import Context


def contexts() -> list[Context]:
    return [
        Context("d1#p1", "d1", 2, "第一段证据内容", 0.9, 0, 10),
        Context("d2#p1", "d2", 5, "第二段证据内容", 0.8, 0, 10),
    ]


def test_context_block_numbered() -> None:
    block = format_context_block(contexts())
    assert "[1] 文档=d1 页码=2" in block
    assert "[2] 文档=d2 页码=5" in block


def test_empty_context_block() -> None:
    assert "（空）" in format_context_block([])


def test_messages_start_with_system() -> None:
    messages = build_messages("问题", contexts())
    assert messages[0]["role"] == "system"
    assert messages[0]["content"] == SYSTEM_PROMPT
    assert messages[-1]["role"] == "user"
    assert "【证据】" in messages[-1]["content"]
    assert "【问题】" in messages[-1]["content"]


def test_history_window_limited() -> None:
    history = []
    for index in range(6):
        history.append({"role": "user", "content": f"历史问题{index}"})
        history.append({"role": "assistant", "content": f"历史回答{index}"})

    messages = build_messages("当前问题", contexts(), history, history_turns=2)
    history_messages = messages[1:-1]
    assert len(history_messages) == 4
    assert history_messages[0]["content"] == "历史问题4"


def test_history_disabled_when_turns_zero() -> None:
    history = [{"role": "user", "content": "旧问题"}]
    messages = build_messages("新问题", contexts(), history, history_turns=0)
    assert len(messages) == 2


def test_rewrite_messages_contain_instruction() -> None:
    messages = build_rewrite_messages("它呢", [{"role": "user", "content": "什么是 RRF"}])
    assert "查询重写器" in messages[0]["content"]
    assert messages[-1]["content"] == "它呢"


def test_refuse_text_is_chinese() -> None:
    assert "知识库" in REFUSE_TEXT


def test_prompt_requires_per_item_citation() -> None:
    """每条结论单独标注。实测加强约束后标记密度从 1 个升到 5 个。"""
    assert "每一个列表项" in SYSTEM_PROMPT
    assert "每一个独立结论" in SYSTEM_PROMPT
    assert "禁止一段只标一次" in SYSTEM_PROMPT


def test_is_refusal_detects_refuse_text() -> None:
    assert is_refusal(REFUSE_TEXT) is True
    assert is_refusal("当前知识库中没有找到足以回答该问题的内容。") is True
    assert is_refusal("系统的向量库是 Milvus[[1]]。") is False
