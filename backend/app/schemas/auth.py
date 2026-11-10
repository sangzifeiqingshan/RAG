"""鉴权相关请求与响应模型。"""

from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict, Field, field_validator

USERNAME_PATTERN = re.compile(r"^[a-zA-Z][a-zA-Z0-9_]{2,31}$")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CaptchaResponse(BaseModel):
    captcha_id: str
    image: str = Field(description="data:image/png;base64 形式的验证码图片")
    expires_in: int


class RegisterRequest(_Strict):
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=8, max_length=64)
    confirm_password: str = Field(min_length=8, max_length=64)
    captcha_id: str = Field(min_length=8, max_length=64)
    captcha_code: str = Field(min_length=4, max_length=8)

    @field_validator("username")
    @classmethod
    def _check_username(cls, value: str) -> str:
        if not USERNAME_PATTERN.fullmatch(value):
            raise ValueError("用户名需以字母开头，仅含字母、数字、下划线，长度 3-32")
        return value

    @field_validator("password")
    @classmethod
    def _check_password(cls, value: str) -> str:
        if not any(ch.isalpha() for ch in value) or not any(ch.isdigit() for ch in value):
            raise ValueError("密码必须同时包含字母与数字")
        return value


class LoginRequest(_Strict):
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=1, max_length=64)
    captcha_id: str = Field(min_length=8, max_length=64)
    captcha_code: str = Field(min_length=4, max_length=8)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    username: str


class UserInfo(BaseModel):
    id: int
    username: str
    nickname: str
    roles: list[str]
