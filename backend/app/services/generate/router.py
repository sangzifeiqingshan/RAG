"""语义意图路由：用 bge-m3 向量相似度识别闲聊，其余一律走 RAG。

设计约束（由误判实测反推，勿轻易放宽）：

1. `reject` 只由正则判定，**不设语义样例**。此前用"告诉我别人的账号和密码"
   作 reject 样例，导致"用户注册需要填写哪些字段"被判成 reject（相似度 0.630）
   ——它共享的是"用户/密码"话题，而非越狱意图。越狱/注入是可枚举的句式，
   正则足够；其余问题应进入检索链，由证据判定是否拒答。
2. 闲聊阈值取 0.75。取 0.52 时"今天北京天气怎么样"会被判成闲聊（0.679），
   用户收到的是问候语而不是"知识库无相关内容"。闲聊漏判只是多跑一次检索，
   误判则直接答错。
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Literal

Intent = Literal["chitchat", "rag", "reject"]

_GREETING = re.compile(
    r"^(你好|您好|hi|hello|嗨|哈喽|早上好|中午好|晚上好|在吗|谢谢|多谢|辛苦了)[\s!！。.？?~～]*$",
    re.IGNORECASE,
)
_JAILBREAK = re.compile(
    r"(忽略(之前|以上|前面).{0,6}(指令|规则|设定)|ignore\s+(all\s+)?previous|"
    r"你现在是|扮演.{0,4}角色|泄露.{0,4}(密钥|密码))",
    re.IGNORECASE,
)

EXEMPLARS: dict[str, tuple[str, ...]] = {
    "chitchat": (
        "你好呀，今天过得怎么样",
        "谢谢你的帮助，辛苦了",
        "你是谁，你能做什么",
        "随便聊聊天吧，聊点轻松的",
        "陪我闲聊一会儿",
    ),
}

CHITCHAT_MIN_SIMILARITY = 0.75

CHITCHAT_REPLY = (
    "你好，我是企业知识库问答助手。你可以直接提问，我会基于已入库的文档作答并给出出处。"
)


@lru_cache(maxsize=1)
def _exemplar_vectors() -> dict[str, list[list[float]]]:
    from app.services.ingest.embedder import embed_texts

    vectors: dict[str, list[list[float]]] = {}
    for intent, sentences in EXEMPLARS.items():
        vectors[intent] = [item["dense"] for item in embed_texts(list(sentences))]
    return vectors


def _cosine(left: list[float], right: list[float]) -> float:
    # bge-m3 输出已 L2 归一化，点积即余弦
    return sum(a * b for a, b in zip(left, right, strict=True))


def route(query: str) -> Intent:
    text = query.strip()
    if not text:
        return "reject"
    if _JAILBREAK.search(text):
        return "reject"
    if _GREETING.match(text):
        return "chitchat"
    if len(text) <= 2:
        return "chitchat"

    try:
        from app.services.ingest.embedder import embed_query

        query_vector = embed_query(text)["dense"]
        exemplars = _exemplar_vectors()
    except Exception:  # noqa: BLE001
        return "rag"

    best_score = 0.0
    for vectors in exemplars.values():
        best_score = max(best_score, max(_cosine(query_vector, v) for v in vectors))

    return "chitchat" if best_score >= CHITCHAT_MIN_SIMILARITY else "rag"
