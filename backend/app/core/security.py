"""安全组件：密码哈希、JWT、图形验证码。"""

from __future__ import annotations

import base64
import io
import random
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from PIL import Image, ImageDraw, ImageFont

from app.core.settings import get_settings

_hasher = PasswordHasher(time_cost=2, memory_cost=65536, parallelism=2)

# 剔除易混淆字符 0/O/1/I/L
CAPTCHA_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"

_FONT_CANDIDATES = (
    "C:/Windows/Fonts/arialbd.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)


class TokenError(Exception):
    """JWT 无效或已过期。"""


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    try:
        return _hasher.check_needs_rehash(password_hash)
    except InvalidHashError:
        return True


def create_access_token(user_id: int, username: str, minutes: int | None = None) -> str:
    cfg = get_settings()
    expire_minutes = minutes if minutes is not None else cfg.security.access_token_minutes
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "username": username,
        "iat": now,
        "exp": now + timedelta(minutes=expire_minutes),
    }
    return jwt.encode(
        payload,
        cfg.security.jwt_secret.get_secret_value(),
        algorithm=cfg.security.jwt_algorithm,
    )


def decode_token(token: str) -> dict[str, Any]:
    cfg = get_settings()
    try:
        return jwt.decode(
            token,
            cfg.security.jwt_secret.get_secret_value(),
            algorithms=[cfg.security.jwt_algorithm],
        )
    except jwt.PyJWTError as exc:
        raise TokenError(str(exc)) from exc


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for candidate in _FONT_CANDIDATES:
        if Path(candidate).is_file():
            try:
                return ImageFont.truetype(candidate, size)
            except OSError:
                continue
    return ImageFont.load_default()


def generate_captcha(
    length: int | None = None,
    width: int = 120,
    height: int = 44,
) -> tuple[str, str]:
    """生成图形验证码，返回 (code, png_base64)。"""
    cfg = get_settings()
    size = length if length is not None else cfg.security.captcha_length
    code = "".join(secrets.choice(CAPTCHA_ALPHABET) for _ in range(size))

    image = Image.new("RGB", (width, height), (245, 247, 250))
    draw = ImageDraw.Draw(image)
    font = _load_font(30)

    for _ in range(4):
        draw.line(
            (
                random.randint(0, width),
                random.randint(0, height),
                random.randint(0, width),
                random.randint(0, height),
            ),
            fill=(random.randint(150, 200), random.randint(150, 200), random.randint(150, 200)),
            width=1,
        )

    step = width // (size + 1)
    for index, char in enumerate(code):
        color = (random.randint(20, 90), random.randint(20, 90), random.randint(90, 160))
        x = step * (index + 1) - 8 + random.randint(-3, 3)
        y = random.randint(2, max(3, height - 36))
        draw.text((x, y), char, font=font, fill=color)

    for _ in range(120):
        draw.point(
            (random.randint(0, width), random.randint(0, height)),
            fill=(random.randint(160, 220), random.randint(160, 220), random.randint(160, 220)),
        )

    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    return code, f"data:image/png;base64,{encoded}"
