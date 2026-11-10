"""上游异常的文案翻译：用户要能看到「该等一会儿」而不是「RateLimitError」。"""

from __future__ import annotations

from app.services.generate.llm import friendly_error


class RateLimitError(Exception):
    """模拟 openai.RateLimitError（按类名匹配，不依赖真实 SDK 异常）。"""


class APITimeoutError(Exception):
    pass


def test_rate_limit_by_class_name() -> None:
    assert friendly_error(RateLimitError("429")) == "上游大模型限流，请稍后重试"


def test_rate_limit_by_message() -> None:
    exc = RuntimeError('{"code": "limit_requests", "message": "exceeded"}')
    assert friendly_error(exc) == "上游大模型限流，请稍后重试"


def test_timeout() -> None:
    assert friendly_error(APITimeoutError("Request timed out")) == "大模型响应超时，请稍后重试"


def test_unknown_error_keeps_type_name() -> None:
    assert friendly_error(ValueError("boom")) == "生成失败：ValueError"
