"""限流退避：能重试的才重试，吐过字就不能重试。"""

from __future__ import annotations

import pytest
from app.services.generate import llm as llm_module
from app.services.generate.llm import is_retryable, stream_chat


class RateLimitError(Exception):
    """模拟 openai.RateLimitError（按类名判定）。"""


class AuthenticationError(Exception):
    pass


def test_retryable_by_class_name() -> None:
    assert is_retryable(RateLimitError("429")) is True


def test_retryable_by_message() -> None:
    assert is_retryable(RuntimeError('{"code": "limit_requests"}')) is True
    assert is_retryable(RuntimeError("Error code: 503")) is True


def test_auth_error_not_retryable() -> None:
    assert is_retryable(AuthenticationError("invalid api key")) is False


def test_plain_error_not_retryable() -> None:
    assert is_retryable(ValueError("bad payload")) is False


@pytest.fixture()
def no_sleep(monkeypatch):
    monkeypatch.setattr(llm_module.time, "sleep", lambda _s: None)


def _fake_client(script: list[object]):
    """按顺序返回预设结果：字符串列表代表流式分片，异常对象则抛出。"""

    class _Stream:
        def __init__(self, chunks):
            self._chunks = chunks

        def __iter__(self):
            for item in self._chunks:
                if isinstance(item, Exception):
                    raise item
                chunk = type(
                    "Chunk",
                    (),
                    {"choices": [type("C", (), {"delta": type("D", (), {"content": item})()})()]},
                )()
                yield chunk

    class _Completions:
        def __init__(self):
            self.calls = 0

        def create(self, **kwargs):  # noqa: ANN003, ANN201
            item = script[self.calls]
            self.calls += 1
            if isinstance(item, Exception):
                raise item
            return _Stream(item)

    class _Chat:
        def __init__(self):
            self.completions = _Completions()

    class _Client:
        def __init__(self):
            self.chat = _Chat()

    return _Client()


def test_stream_retries_before_first_delta(monkeypatch, no_sleep) -> None:
    client = _fake_client([RateLimitError("429"), ["你好", "世界"]])
    monkeypatch.setattr(llm_module, "_client", lambda: client)

    assert "".join(stream_chat([{"role": "user", "content": "hi"}])) == "你好世界"
    assert client.chat.completions.calls == 2


def test_stream_does_not_retry_after_emitting(monkeypatch, no_sleep) -> None:
    """已经吐过字再重试会把前半段重复一遍，必须直接抛。"""
    client = _fake_client([["前半段", RateLimitError("429")], ["不该走到这里"]])
    monkeypatch.setattr(llm_module, "_client", lambda: client)

    received: list[str] = []
    with pytest.raises(RateLimitError):
        for delta in stream_chat([{"role": "user", "content": "hi"}]):
            received.append(delta)

    assert received == ["前半段"]
    assert client.chat.completions.calls == 1


def test_stream_raises_after_exhausting_retries(monkeypatch, no_sleep) -> None:
    client = _fake_client([RateLimitError("429"), RateLimitError("429"), RateLimitError("429")])
    monkeypatch.setattr(llm_module, "_client", lambda: client)

    with pytest.raises(RateLimitError):
        list(stream_chat([{"role": "user", "content": "hi"}]))
    assert client.chat.completions.calls == 3


def test_stream_does_not_retry_non_retryable(monkeypatch, no_sleep) -> None:
    client = _fake_client([AuthenticationError("invalid api key")])
    monkeypatch.setattr(llm_module, "_client", lambda: client)

    with pytest.raises(AuthenticationError):
        list(stream_chat([{"role": "user", "content": "hi"}]))
    assert client.chat.completions.calls == 1
