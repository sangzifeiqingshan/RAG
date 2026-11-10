"""Redis 缓存封装：验证码存储与通用键值操作。"""

from __future__ import annotations

import redis

from app.core.settings import get_settings

_client: redis.Redis | None = None

CAPTCHA_KEY_PREFIX = "captcha:"


def get_redis() -> redis.Redis:
    global _client
    if _client is None:
        cfg = get_settings()
        _client = redis.Redis(
            host=cfg.redis.host,
            port=cfg.redis.port,
            db=cfg.redis.db,
            password=cfg.redis.password.get_secret_value() if cfg.redis.password else None,
            decode_responses=True,
            socket_connect_timeout=3,
            socket_timeout=3,
        )
    return _client


def save_captcha(captcha_id: str, code: str, ttl_seconds: int) -> None:
    get_redis().setex(f"{CAPTCHA_KEY_PREFIX}{captcha_id}", ttl_seconds, code.upper())


def peek_captcha(captcha_id: str) -> str | None:
    value = get_redis().get(f"{CAPTCHA_KEY_PREFIX}{captcha_id}")
    return value.upper() if value else None


def consume_captcha(captcha_id: str, code: str) -> bool:
    """校验并一次性销毁验证码。"""
    key = f"{CAPTCHA_KEY_PREFIX}{captcha_id}"
    expected = get_redis().getdel(key)
    if not expected:
        return False
    return expected.upper() == code.strip().upper()
