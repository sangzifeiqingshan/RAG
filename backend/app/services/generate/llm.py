"""通义千问（DashScope OpenAI 兼容模式）调用封装。

限流（429）是这个账号上的常态：免费额度按 QPS 限，连续提问必撞。
SDK 自带的 `max_retries=1` 只会立刻重试一次、没有退避，撞上了照样失败，
或者表现为「这一问莫名慢了好几秒」。这里在应用层做指数退避。

流式重试有一条硬约束：**一旦已经吐字，就不能重试**——重试会把前半段
再说一遍。所以 `stream_chat` 只在「第一个 delta 之前」允许重试。
"""

from __future__ import annotations

import time
from collections.abc import Iterator

from app.core.logging import get_logger
from app.core.settings import get_settings

log = get_logger("services.generate.llm")

# 这些异常重试有意义：限流、超时、连接抖动、上游 5xx
_RETRYABLE = {
    "RateLimitError",
    "APITimeoutError",
    "APIConnectionError",
    "InternalServerError",
    "APIStatusError",
}


class LLMNotConfiguredError(RuntimeError):
    """未配置 API Key。"""


def _client():
    from openai import OpenAI

    cfg = get_settings()
    if not cfg.llm.configured:
        raise LLMNotConfiguredError("未配置 LLM__API_KEY 或 DASHSCOPE_API_KEY")
    return OpenAI(
        api_key=cfg.llm.api_key.get_secret_value(),
        base_url=cfg.llm.base_url,
        timeout=cfg.spec.generator.timeout_s,
        # 重试交给下面这层，SDK 自己的重试关掉，避免两套退避叠在一起
        max_retries=0,
    )


def is_retryable(exc: Exception) -> bool:
    """限流 / 超时 / 连接失败 / 上游 5xx 值得重试；其余（鉴权、参数错）重试也没用。"""
    if type(exc).__name__ in _RETRYABLE:
        return True
    text = str(exc)
    return any(
        marker in text
        for marker in ("limit_requests", "429", "503", "502", "500", "timed out", "overloaded")
    )


def _backoff(attempt: int) -> float:
    cfg = get_settings().llm
    return cfg.retry_backoff_s * (2**attempt)


def stream_chat(
    messages: list[dict],
    temperature: float | None = None,
    top_p: float | None = None,
    max_tokens: int | None = None,
    model: str | None = None,
) -> Iterator[str]:
    spec = get_settings().spec.generator
    attempts = max(1, get_settings().llm.retry_attempts)
    payload = {
        "model": model or spec.model,
        "messages": messages,
        "temperature": spec.temperature if temperature is None else temperature,
        "top_p": spec.top_p if top_p is None else top_p,
        "max_tokens": spec.max_tokens if max_tokens is None else max_tokens,
        "stream": True,
    }

    for attempt in range(attempts):
        emitted = False
        try:
            response = _client().chat.completions.create(**payload)
            for chunk in response:
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta.content
                if delta:
                    emitted = True
                    yield delta
            return
        except Exception as exc:  # noqa: BLE001
            last = attempt == attempts - 1
            if emitted or last or not is_retryable(exc):
                raise
            delay = _backoff(attempt)
            log.warning("上游限流/抖动，{:.1f}s 后重试（第 {} 次）：{}", delay, attempt + 1, exc)
            time.sleep(delay)


def complete(
    messages: list[dict],
    temperature: float = 0.0,
    max_tokens: int = 64,
    model: str | None = None,
) -> str:
    spec = get_settings().spec.generator
    attempts = max(1, get_settings().llm.retry_attempts)

    for attempt in range(attempts):
        try:
            response = _client().chat.completions.create(
                model=model or spec.model,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                stream=False,
            )
            if not response.choices:
                return ""
            return (response.choices[0].message.content or "").strip()
        except Exception as exc:  # noqa: BLE001
            last = attempt == attempts - 1
            if last or not is_retryable(exc):
                raise
            delay = _backoff(attempt)
            log.warning("上游限流/抖动，{:.1f}s 后重试（第 {} 次）：{}", delay, attempt + 1, exc)
            time.sleep(delay)
    return ""


# 上游错误的用户可读文案。原始异常名（RateLimitError / APITimeoutError）
# 对用户没有意义，而这两种恰恰是最常见的、重试就能好的失败。
_ERROR_TEXT = {
    "RateLimitError": "上游大模型限流，请稍后重试",
    "APITimeoutError": "大模型响应超时，请稍后重试",
    "APIConnectionError": "无法连接大模型服务，请检查网络后重试",
    "AuthenticationError": "大模型鉴权失败，请检查 API Key 配置",
}


def friendly_error(exc: Exception) -> str:
    """把上游异常翻译成用户能照做的提示。"""
    name = type(exc).__name__
    if name in _ERROR_TEXT:
        return _ERROR_TEXT[name]
    text = str(exc)
    if "limit_requests" in text or "429" in text:
        return _ERROR_TEXT["RateLimitError"]
    if "timed out" in text.lower() or "timeout" in text.lower():
        return _ERROR_TEXT["APITimeoutError"]
    return f"生成失败：{name}"
