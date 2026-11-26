"""对话接口：SSE 流式问答，带语义路由、混合检索、重排与引用回填。"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator

from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from app.core.db import open_session
from app.core.deps import CurrentUser, DbSession
from app.core.logging import get_logger
from app.core.settings import get_settings
from app.models.conversation import Conversation, Message
from app.models.user import User
from app.schemas.chat import ChatRequest
from app.schemas.suggest import SuggestionOut
from app.services import faq as faq_service
from app.services import metrics as metrics_service
from app.services import qa_cache
from app.services import suggest as suggest_service
from app.services.generate.citation import citation_payload, resolve_citations
from app.services.generate.llm import friendly_error, stream_chat
from app.services.generate.prompt import REFUSE_TEXT, build_messages, is_refusal
from app.services.generate.rewrite import rewrite
from app.services.generate.router import CHITCHAT_REPLY, route
from app.services.ingest.persist import active_versions_for_kbs
from app.services.retrieve.filters import QueryFilters, UserContext
from app.services.retrieve.pipeline import retrieve_multi_hop

router = APIRouter(prefix="/api/v1/chat", tags=["对话"])
log = get_logger("api.chat")

SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}

# 允许前端切换的模型白名单，防止把任意字符串透传给上游
ALLOWED_MODELS = {"qwen-max", "qwen-max-latest", "qwen-plus", "qwen-turbo"}


def _resolve_model(requested: str | None) -> str:
    default = get_settings().spec.generator.model
    if requested and requested in ALLOWED_MODELS:
        return requested
    return default


def _sse(event: str, payload: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


# 秒回通道（问答对 / 语义缓存 / 闲聊 / 拒答）本来是一次性吐整段，
# 前端感知是「卡一下，然后砸出一大块」，和 RAG 通道的逐字出现完全两种观感。
# 这里按小块推、块间留极短间隔，让 token 事件在所有通道上语义一致：永远是增量文本。
# 总时长压在 250ms 内，不牺牲秒回——长答案自动加大块尺寸而不是加长等待。
_TEXT_STREAM_TARGET_MS = 250
_TEXT_STREAM_MIN_CHUNK = 12
_TEXT_STREAM_MAX_DELAY_MS = 18


def _stream_text(text: str) -> Iterator[str]:
    """把整段文本切成若干 token 事件推出去。"""
    if not text:
        return
    frames = max(1, _TEXT_STREAM_TARGET_MS // _TEXT_STREAM_MAX_DELAY_MS)
    size = max(_TEXT_STREAM_MIN_CHUNK, -(-len(text) // frames))
    count = -(-len(text) // size)
    delay = min(_TEXT_STREAM_MAX_DELAY_MS, _TEXT_STREAM_TARGET_MS / count) / 1000
    for start in range(0, len(text), size):
        yield _sse("token", {"delta": text[start : start + size]})
        if start + size < len(text):
            time.sleep(delay)


def _user_context(user: User, kb_ids: list[str]) -> UserContext:
    return UserContext(
        tenant_id="t1",
        depts=[],
        levels=["public", "internal"],
        kb_ids=kb_ids,
    )


GENERAL_SYSTEM = (
    "你是通用问答助手。当前问题不在知识库覆盖范围内，请用自己的知识直接回答。"
    "回答要准确、简洁，不确定的内容要如实说明。使用简体中文。"
)

# 生成层拒答探测标记：LLM 输出的开头出现该片段即判定为拒答话术。
# 取拒答话术的前缀，正常回答几乎不可能以前缀形式包含这十个字。
_REFUSE_PROBE = "当前知识库中没有找到"


def _stream_general(
    query: str,
    history,
    payload,
    session_id: str,
    started: float,
    user_id: int,
    retrieval_ms: int = 0,
) -> Iterator[str]:
    """通用兜底：知识库未命中时让大模型脱离知识库自由回答。"""
    messages = [{"role": "system", "content": GENERAL_SYSTEM}]
    if history and payload.history_turns > 0:
        messages.extend(history[-payload.history_turns * 2 :])
    messages.append({"role": "user", "content": query})

    model = _resolve_model(payload.model)
    buffer: list[str] = []
    first_token_ms = 0
    try:
        for delta in stream_chat(
            messages,
            temperature=payload.temperature,
            top_p=payload.top_p,
            max_tokens=payload.max_tokens,
            model=model,
        ):
            if not first_token_ms:
                first_token_ms = int((time.perf_counter() - started) * 1000)
            buffer.append(delta)
            yield _sse("token", {"delta": delta})
    except Exception as exc:  # noqa: BLE001
        log.exception("通用兜底生成失败")
        yield _sse("error", {"message": friendly_error(exc)})
        yield _sse("done", {"elapsed_ms": 0, "coverage": 0.0, "unsourced": True})
        return

    answer = "".join(buffer)
    elapsed = int((time.perf_counter() - started) * 1000)
    message_id = (
        _save_message(session_id, "assistant", answer, elapsed_ms=elapsed) if session_id else None
    )
    metrics_service.record(
        user_id=user_id,
        question=query,
        answer_from="general",
        intent="rag",
        session_id=session_id,
        kb_ids=payload.kb_ids,
        retrieval_ms=retrieval_ms,
        first_token_ms=first_token_ms,
        total_ms=elapsed,
    )
    yield _sse(
        "done",
        {
            "elapsed_ms": elapsed,
            "first_token_ms": first_token_ms,
            "coverage": 0.0,
            "unsourced": False,
            "answer_from": "general",
            "message_id": message_id,
        },
    )


def _save_message(
    session_id: str,
    role: str,
    content: str,
    citations: list[dict] | None = None,
    coverage: float = 0.0,
    unsourced: bool = False,
    elapsed_ms: int = 0,
) -> int | None:
    """在独立会话里落库，避免复用请求作用域的 Session（流式响应下生命周期不确定）。"""
    try:
        with open_session() as db:
            row = Message(
                session_id=session_id,
                role=role,
                content=content,
                citations=json.dumps(citations or [], ensure_ascii=False),
                coverage=coverage,
                unsourced=unsourced,
                elapsed_ms=elapsed_ms,
            )
            db.add(row)
            owner = db.scalar(select(Conversation).where(Conversation.session_id == session_id))
            if owner is not None:
                owner.message_count = owner.message_count + 1
                # 首轮问答用问题本身做会话标题，便于侧边栏识别
                if owner.title in {"", "新对话"} and role == "user":
                    owner.title = content[:20]
            db.commit()
            return row.id
    except Exception:  # noqa: BLE001
        log.exception("消息落库失败 session_id={}", session_id)
        return None


@router.post("/stream", summary="流式问答")
def chat_stream(payload: ChatRequest, user: CurrentUser, db: DbSession) -> StreamingResponse:
    cfg = get_settings()
    if not cfg.llm.configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="大模型未配置，请设置 DASHSCOPE_API_KEY",
        )

    if payload.session_id:
        owned = db.scalar(
            select(Conversation).where(
                Conversation.session_id == payload.session_id,
                Conversation.user_id == user.id,
            )
        )
        if owned is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="会话不存在或无权访问"
            )

    history = [turn.model_dump() for turn in payload.history]
    session_id = payload.session_id

    def event_stream() -> Iterator[str]:
        started = time.perf_counter()
        intent = route(payload.query)

        if intent == "chitchat":
            if session_id:
                _save_message(session_id, "user", payload.query)
                _save_message(session_id, "assistant", CHITCHAT_REPLY)
            yield _sse("meta", {"intent": intent, "context_count": 0, "degraded": []})
            yield from _stream_text(CHITCHAT_REPLY)
            yield _sse("done", {"elapsed_ms": 0, "coverage": 0.0, "unsourced": False})
            metrics_service.record(
                user_id=user.id,
                question=payload.query,
                answer_from="chitchat",
                intent=intent,
                session_id=session_id,
                kb_ids=payload.kb_ids,
                total_ms=int((time.perf_counter() - started) * 1000),
            )
            return

        if intent == "reject":
            if session_id:
                _save_message(session_id, "user", payload.query)
                _save_message(session_id, "assistant", REFUSE_TEXT, unsourced=True)
            yield _sse("meta", {"intent": intent, "context_count": 0, "degraded": []})
            yield from _stream_text(REFUSE_TEXT)
            yield _sse("done", {"elapsed_ms": 0, "coverage": 0.0, "unsourced": True})
            metrics_service.record(
                user_id=user.id,
                question=payload.query,
                answer_from="refuse",
                intent=intent,
                session_id=session_id,
                kb_ids=payload.kb_ids,
                total_ms=int((time.perf_counter() - started) * 1000),
                refused=True,
                refused_by="router",
                unsourced=True,
            )
            return

        if session_id:
            _save_message(session_id, "user", payload.query)

        # ① 语义缓存短路：相似历史问题直接复用回答，零 LLM 调用
        doc_versions = active_versions_for_kbs(db, payload.kb_ids)
        version_signature = qa_cache.version_signature(doc_versions)
        cache_hit = qa_cache.lookup(payload.query, payload.kb_ids, version_signature)
        if cache_hit is not None and not payload.skip_cache:
            answer = cache_hit.answer
            message_id = (
                _save_message(session_id, "assistant", answer, elapsed_ms=0) if session_id else None
            )
            yield _sse(
                "meta",
                {
                    "intent": intent,
                    "answer_from": "cache",
                    "similar_question": cache_hit.question,
                    "context_count": 0,
                    "degraded": [],
                },
            )
            yield from _stream_text(answer)
            metrics_service.record(
                user_id=user.id,
                question=payload.query,
                answer_from="cache",
                intent=intent,
                session_id=session_id,
                kb_ids=payload.kb_ids,
                total_ms=int((time.perf_counter() - started) * 1000),
            )
            yield _sse(
                "done",
                {
                    "elapsed_ms": int((time.perf_counter() - started) * 1000),
                    "coverage": 0.0,
                    "unsourced": False,
                    "answer_from": "cache",
                    "message_id": message_id,
                },
            )
            return

        # ② FAQ 精确问答短路：语义命中标准问答对，直接返回人工审核答案
        faq_hit = faq_service.match_faq(db, payload.query, payload.kb_ids)
        if faq_hit is not None:
            answer = faq_hit.answer
            message_id = (
                _save_message(session_id, "assistant", answer, elapsed_ms=0) if session_id else None
            )
            yield _sse(
                "meta",
                {
                    "intent": intent,
                    "answer_from": "faq",
                    "faq_id": faq_hit.faq_id,
                    "context_count": 0,
                    "degraded": [],
                },
            )
            yield from _stream_text(answer)
            metrics_service.record(
                user_id=user.id,
                question=payload.query,
                answer_from="faq",
                intent=intent,
                session_id=session_id,
                kb_ids=payload.kb_ids,
                total_ms=int((time.perf_counter() - started) * 1000),
            )
            yield _sse(
                "done",
                {
                    "elapsed_ms": int((time.perf_counter() - started) * 1000),
                    "coverage": 0.0,
                    "unsourced": False,
                    "answer_from": "faq",
                    "message_id": message_id,
                },
            )
            return

        standalone = rewrite(payload.query, history, payload.history_turns)
        filters = (
            QueryFilters(**payload.filters.model_dump()) if payload.filters is not None else None
        )
        filters = filters or QueryFilters()
        # P1：默认只检索各文档的 active_version（legacy 文档按 version=1 兜底）；
        # doc_versions / version_signature 已在缓存短路前计算。
        filters.doc_versions = doc_versions
        ctx = _user_context(user, payload.kb_ids)
        result = retrieve_multi_hop(standalone, ctx, filters, mode=payload.retrieval_mode)

        yield _sse(
            "meta",
            {
                "intent": intent,
                "answer_from": "rag",
                "rewritten_query": standalone,
                "context_count": len(result.contexts),
                "retrieval_ms": result.elapsed_ms,
                "rerank_top1": round(result.rerank_top1, 4),
                "degraded": result.degraded,
                "refused": result.refused,
                "refuse_reason": result.refuse_reason,
            },
        )

        if result.refused:
            # 严格模式：拒答；通用模式：让大模型脱离知识库自由回答
            if payload.fallback == "general":
                yield _sse(
                    "meta",
                    {
                        "intent": intent,
                        "answer_from": "general",
                        "context_count": 0,
                        "degraded": [],
                    },
                )
                yield from _stream_general(
                    payload.query,
                    history,
                    payload,
                    session_id,
                    started,
                    user.id,
                    result.elapsed_ms,
                )
                return

            message_id = (
                _save_message(session_id, "assistant", REFUSE_TEXT, unsourced=True)
                if session_id
                else None
            )
            yield from _stream_text(REFUSE_TEXT)
            metrics_service.record(
                user_id=user.id,
                question=payload.query,
                answer_from="refuse",
                intent=intent,
                session_id=session_id,
                kb_ids=payload.kb_ids,
                retrieval_ms=result.elapsed_ms,
                total_ms=result.elapsed_ms,
                context_count=len(result.contexts),
                rerank_top1=result.rerank_top1,
                refused=True,
                refused_by="retrieval",
                unsourced=True,
                answerability=result.answerability,
            )
            yield _sse(
                "done",
                {
                    "elapsed_ms": result.elapsed_ms,
                    "retrieval_ms": result.elapsed_ms,
                    "rerank_top1": round(result.rerank_top1, 4),
                    "coverage": 0.0,
                    "unsourced": True,
                    "refused_by": "retrieval",
                    "message_id": message_id,
                },
            )
            return

        messages = build_messages(standalone, result.contexts, history, payload.history_turns)

        buffer: list[str] = []
        model = _resolve_model(payload.model)
        # 生成层拒答探测：LLM 开头输出拒答话术时，先缓冲判定再放行流式。
        # 若判定为拒答且处于通用模式，丢弃缓冲改走大模型自由回答（兜底）。
        probe_flushed = False
        gen_refused = False
        # 首字时间 = 检索 + 排队 + prefill。它是用户实际盯着转圈的时长，
        # 与总耗时分开记，才能判断该砍上下文还是该换更快的模型。
        first_token_ms = 0
        try:
            for delta in stream_chat(
                messages,
                temperature=payload.temperature,
                top_p=payload.top_p,
                max_tokens=payload.max_tokens,
                model=model,
            ):
                buffer.append(delta)
                if not probe_flushed:
                    text_so_far = "".join(buffer)
                    if _REFUSE_PROBE in text_so_far:
                        gen_refused = True
                        break
                    if len(text_so_far) >= len(_REFUSE_PROBE):
                        probe_flushed = True
                        if not first_token_ms:
                            first_token_ms = int((time.perf_counter() - started) * 1000)
                        yield _sse("token", {"delta": text_so_far})
                    continue
                if not first_token_ms:
                    first_token_ms = int((time.perf_counter() - started) * 1000)
                yield _sse("token", {"delta": delta})
        except Exception as exc:  # noqa: BLE001
            log.exception("生成失败")
            yield _sse("error", {"message": friendly_error(exc)})
            yield _sse("done", {"elapsed_ms": 0, "coverage": 0.0, "unsourced": True})
            return

        if gen_refused and payload.fallback == "general":
            # 生成层证据不足 + 通用模式 → 大模型脱离知识库自由回答
            yield _sse(
                "meta",
                {"intent": intent, "answer_from": "general", "context_count": 0, "degraded": []},
            )
            yield from _stream_general(
                payload.query, history, payload, session_id, started, user.id, result.elapsed_ms
            )
            return

        if not probe_flushed and not gen_refused:
            # 回答短于探测窗口：整段补发
            if not first_token_ms:
                first_token_ms = int((time.perf_counter() - started) * 1000)
            yield _sse("token", {"delta": "".join(buffer)})

        if gen_refused:
            # 严格模式：探测期间拒答文本被缓冲未下发，这里补发拒答话术
            yield _sse("token", {"delta": REFUSE_TEXT})

        full_answer = REFUSE_TEXT if gen_refused else "".join(buffer)
        report = resolve_citations(full_answer, result.contexts)
        items = citation_payload(report)
        elapsed = int((time.perf_counter() - started) * 1000)

        # 把本轮问答写入语义缓存，后续相似问题直接复用（仅在正常回答时缓存，
        # 拒答/空答案不入缓存，避免缓存住无效回答）
        if report.answer and not is_refusal(report.answer) and not payload.skip_cache:
            qa_cache.store(payload.query, report.answer, payload.kb_ids, version_signature)

        message_id = (
            _save_message(
                session_id,
                "assistant",
                report.answer,
                citations=items,
                coverage=report.coverage,
                unsourced=report.unsourced,
                elapsed_ms=elapsed,
            )
            if session_id
            else None
        )

        metrics_service.record(
            user_id=user.id,
            question=payload.query,
            answer_from="rag",
            intent=intent,
            session_id=session_id,
            kb_ids=payload.kb_ids,
            retrieval_ms=result.elapsed_ms,
            first_token_ms=first_token_ms,
            total_ms=elapsed,
            context_count=len(result.contexts),
            rerank_top1=result.rerank_top1,
            coverage=report.coverage,
            refused=is_refusal(report.answer),
            refused_by="generator" if is_refusal(report.answer) else "",
            unsourced=report.unsourced,
            # P4 监控扩展：token 为字符估算（流式响应无 usage）；answerability 来自检索层分类
            token_count=len(report.answer) // 2,
            citation_count=len(report.citations),
            answerability=result.answerability,
            hop_rounds=len(result.hop_trace),
        )
        yield _sse("citation", {"items": items})
        yield _sse(
            "done",
            {
                "elapsed_ms": elapsed,
                "retrieval_ms": result.elapsed_ms,
                "first_token_ms": first_token_ms,
                "rerank_top1": round(result.rerank_top1, 4),
                "coverage": report.coverage,
                "unsourced": report.unsourced,
                "invalid_indices": report.invalid_indices,
                "refused_by": "generator" if is_refusal(report.answer) else None,
                "message_id": message_id,
            },
        )

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


@router.get("/suggestions", response_model=SuggestionOut, summary="推荐问题")
def suggestions(
    db: DbSession,
    user: CurrentUser,
    session_id: str = Query(default="", max_length=64),
    limit: int = Query(default=4, ge=1, le=6),
) -> SuggestionOut:
    """冷启动随机推荐，聊过之后按上下文推荐。

    上下文推荐调用大模型，失败或未配置时静默回退静态池，
    前端因此永远能拿到可点的问题，不会出现空白区域。
    """
    if session_id:
        owned = db.scalar(
            select(Conversation).where(
                Conversation.session_id == session_id,
                Conversation.user_id == user.id,
            )
        )
        if owned is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="会话不存在或无权访问"
            )

        rows = list(
            db.scalars(
                select(Message)
                .where(Message.session_id == session_id)
                .order_by(Message.id.desc())
                .limit(8)
            )
        )
        history = [{"role": row.role, "content": row.content} for row in reversed(rows)]
        if any(turn["role"] == "user" for turn in history):
            anchor = rows[0].id if rows else 0
            items = suggest_service.cached_contextual(session_id, anchor, history, limit)
            if items:
                return SuggestionOut(items=items, source="context")

    return SuggestionOut(items=suggest_service.cold_suggestions(limit), source="cold")
