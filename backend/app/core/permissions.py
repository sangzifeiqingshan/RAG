"""RBAC 权限分级：角色常量与接口级守卫依赖。

三级角色：
- admin  系统管理员：全量能力（含用户管理、运行指标、所有写操作）
- editor 知识库编辑：可创建/维护知识库（上传、编辑分块、FAQ），无用户管理/指标
- user   普通用户：仅提问、查询、只读

用法（FastAPI 路由参数）：
    def foo(db: DbSession, user: CurrentUser, _: Annotated[None, Depends(require_admin)]) -> ...
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException, status

from app.core.deps import CurrentUser
from app.models.user import User

ROLE_ADMIN = "admin"
ROLE_EDITOR = "editor"
ROLE_USER = "user"

# 能力矩阵：角色 -> 可执行能力集合。新增能力时在此登记。
CAPABILITIES: dict[str, frozenset[str]] = {
    ROLE_ADMIN: frozenset({"chat", "kb.read", "kb.write", "metrics", "user.admin"}),
    ROLE_EDITOR: frozenset({"chat", "kb.read", "kb.write"}),
    ROLE_USER: frozenset({"chat", "kb.read"}),
}


def user_roles(user: User) -> set[str]:
    """返回用户的角色 code 集合（懒加载已 selectin，这里直接读取）。"""
    return {role.code for role in user.roles}


def user_capabilities(user: User) -> set[str]:
    caps: set[str] = set()
    for code in user_roles(user):
        caps.update(CAPABILITIES.get(code, set()))
    return caps


def has_capability(user: User, capability: str) -> bool:
    return capability in user_capabilities(user)


def has_role(user: User, *codes: str) -> bool:
    roles = user_roles(user)
    return any(code in roles for code in codes)


def _forbidden(detail: str = "没有操作权限") -> HTTPException:
    return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


def _require_roles(*codes: str):
    """返回一个 FastAPI 依赖，要求当前用户至少拥有 codes 中的一个角色。"""

    def guard(user: CurrentUser) -> User:
        if not has_role(user, *codes):
            raise _forbidden(f"需要以下角色之一：{'、'.join(codes)}")
        return user

    return guard


def _require_capability(capability: str, detail: str | None = None):
    """返回一个 FastAPI 依赖，要求当前用户拥有指定能力。"""

    def guard(user: CurrentUser) -> User:
        if not has_capability(user, capability):
            raise _forbidden(detail or "没有操作权限")
        return user

    return guard


# 常用守卫（作为依赖注入，声明为参数即可强制校验）
require_admin = _require_roles(ROLE_ADMIN)
require_editor = _require_roles(ROLE_ADMIN, ROLE_EDITOR)
require_kb_write = _require_capability("kb.write", "只有管理员或编辑才能管理知识库")
require_user_admin = _require_capability("user.admin", "只有管理员才能管理用户")
require_metrics = _require_capability("metrics", "只有管理员才能查看运行指标")

AdminDep = Annotated[User, Depends(require_admin)]
EditorDep = Annotated[User, Depends(require_editor)]
KbWriteDep = Annotated[User, Depends(require_kb_write)]
