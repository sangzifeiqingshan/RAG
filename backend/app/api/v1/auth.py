"""鉴权接口：图形验证码、注册、登录、当前用户。"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from app.core.cache import consume_captcha, save_captcha
from app.core.deps import CurrentUser, DbSession
from app.core.security import (
    create_access_token,
    generate_captcha,
    hash_password,
    verify_password,
)
from app.core.settings import get_settings
from app.models.user import Role, User
from app.schemas.auth import (
    CaptchaResponse,
    LoginRequest,
    RegisterRequest,
    TokenResponse,
    UserInfo,
)

router = APIRouter(prefix="/api/v1/auth", tags=["鉴权"])

DEFAULT_ROLE_CODE = "user"
DEFAULT_ROLE_NAME = "普通用户"


def _issue_token(user: User) -> TokenResponse:
    cfg = get_settings()
    minutes = cfg.security.access_token_minutes
    return TokenResponse(
        access_token=create_access_token(user.id, user.username, minutes),
        expires_in=minutes * 60,
        username=user.username,
    )


def _ensure_role(db: DbSession, code: str, name: str) -> Role:
    role = db.scalar(select(Role).where(Role.code == code))
    if role is None:
        role = Role(code=code, name=name)
        db.add(role)
        db.flush()
    return role


def _guard_captcha(captcha_id: str, captcha_code: str) -> None:
    if not consume_captcha(captcha_id, captcha_code):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="验证码错误或已过期",
        )


@router.get("/captcha", response_model=CaptchaResponse, summary="获取图形验证码")
def get_captcha() -> CaptchaResponse:
    cfg = get_settings()
    ttl = cfg.security.captcha_ttl_s
    code, image = generate_captcha(cfg.security.captcha_length)
    captcha_id = uuid.uuid4().hex
    save_captcha(captcha_id, code, ttl)
    return CaptchaResponse(captcha_id=captcha_id, image=image, expires_in=ttl)


@router.post(
    "/register",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
    summary="注册",
)
def register(payload: RegisterRequest, db: DbSession) -> TokenResponse:
    if payload.password != payload.confirm_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="两次输入的密码不一致",
        )

    _guard_captcha(payload.captcha_id, payload.captcha_code)

    exists = db.scalar(select(User).where(User.username == payload.username))
    if exists is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="用户名已存在",
        )

    user = User(
        username=payload.username,
        password_hash=hash_password(payload.password),
        nickname=payload.username,
    )
    user.roles.append(_ensure_role(db, DEFAULT_ROLE_CODE, DEFAULT_ROLE_NAME))
    db.add(user)
    db.commit()
    db.refresh(user)

    return _issue_token(user)


@router.post("/login", response_model=TokenResponse, summary="登录")
def login(payload: LoginRequest, db: DbSession) -> TokenResponse:
    _guard_captcha(payload.captcha_id, payload.captcha_code)

    cfg = get_settings()
    user = db.scalar(select(User).where(User.username == payload.username))
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户名或密码错误",
        )

    now = datetime.now()
    if user.locked_until is not None and user.locked_until > now:
        remain = int((user.locked_until - now).total_seconds())
        raise HTTPException(
            status_code=status.HTTP_423_LOCKED,
            detail=f"账号已锁定，请 {remain} 秒后重试",
        )

    if not verify_password(user.password_hash, payload.password):
        user.failed_attempts += 1
        if user.failed_attempts >= cfg.security.login_max_fail:
            user.locked_until = now + timedelta(seconds=cfg.security.login_lock_seconds)
            user.failed_attempts = 0
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_423_LOCKED,
                detail=f"密码错误次数过多，账号锁定 {cfg.security.login_lock_seconds} 秒",
            )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户名或密码错误",
        )

    user.failed_attempts = 0
    user.locked_until = None
    user.last_login_at = now
    db.commit()
    db.refresh(user)

    return _issue_token(user)


@router.get("/me", response_model=UserInfo, summary="当前登录用户")
def me(user: CurrentUser) -> UserInfo:
    return UserInfo(
        id=user.id,
        username=user.username,
        nickname=user.nickname,
        roles=[role.code for role in user.roles],
    )
