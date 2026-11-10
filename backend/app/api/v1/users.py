"""用户管理接口：仅管理员可用。

- 列出用户
- 分配 / 调整角色（admin / editor / user）
- 停用 / 启用用户
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from app.core.deps import CurrentUser, DbSession
from app.core.permissions import AdminDep
from app.models.user import Role, User
from app.schemas.user_admin import UserAdminOut, UserRolesUpdate, UserStatusUpdate

router = APIRouter(prefix="/api/v1/users", tags=["用户管理"])


def _roles(db: DbSession) -> dict[str, Role]:
    return {role.code: role for role in db.scalars(select(Role))}


def _to_out(user: User) -> UserAdminOut:
    return UserAdminOut(
        id=user.id,
        username=user.username,
        nickname=user.nickname,
        roles=[role.code for role in user.roles],
        is_active=user.is_active,
        created_at=user.created_at.strftime("%Y-%m-%d %H:%M:%S") if user.created_at else "",
    )


@router.get("", response_model=list[UserAdminOut], summary="用户列表")
def list_users(db: DbSession, user: CurrentUser, _: AdminDep) -> list[UserAdminOut]:
    rows = db.scalars(select(User).order_by(User.id))
    return [_to_out(u) for u in rows]


@router.patch("/{user_id}/roles", response_model=UserAdminOut, summary="调整用户角色")
def update_user_roles(
    user_id: int, payload: UserRolesUpdate, db: DbSession, user: CurrentUser, _: AdminDep
) -> UserAdminOut:
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")

    codes = payload.normalized
    if not codes:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="角色列表不能为空")

    # 防止管理员把自己降级锁死：至少保留一个 admin
    if target.id == user.id and "admin" not in codes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="不能移除自己的管理员角色",
        )

    role_map = _roles(db)
    target.roles = [role_map[code] for code in sorted(codes)]
    db.commit()
    db.refresh(target)
    return _to_out(target)


@router.patch("/{user_id}/status", response_model=UserAdminOut, summary="启用/停用用户")
def update_user_status(
    user_id: int, payload: UserStatusUpdate, db: DbSession, user: CurrentUser, _: AdminDep
) -> UserAdminOut:
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")

    if target.id == user.id and not payload.is_active:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不能停用自己")

    target.is_active = payload.is_active
    db.commit()
    db.refresh(target)
    return _to_out(target)
