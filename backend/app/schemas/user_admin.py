"""用户管理相关请求与响应模型。"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

ALL_ROLE_CODES = {"admin", "editor", "user"}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class UserAdminOut(BaseModel):
    id: int
    username: str
    nickname: str
    roles: list[str]
    is_active: bool
    created_at: str


class UserRolesUpdate(_Strict):
    roles: list[str] = Field(description="目标角色 code 列表，取值 admin/editor/user")

    @property
    def normalized(self) -> set[str]:
        return {r for r in self.roles if r in ALL_ROLE_CODES}


class UserStatusUpdate(_Strict):
    is_active: bool
