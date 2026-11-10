"""权限分级（RBAC）集成测试：角色守卫、用户管理接口。"""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.models.user import Role, User
from tests.test_auth import login, register

PASSWORD = "Passw0rd123"


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _session(test_engine):
    factory = sessionmaker(bind=test_engine, expire_on_commit=False)
    return factory()


def _make_user(client: TestClient, test_engine, username: str) -> int:
    """注册一个用户并返回其 user_id（查测试库）。"""
    assert register(client, username).status_code == 201
    with _session(test_engine) as db:
        user = db.scalar(select(User).where(User.username == username))
        assert user is not None
        return user.id


def _get_or_create_role(db, code: str, name: str) -> Role:
    role = db.scalar(select(Role).where(Role.code == code))
    if role is None:
        role = Role(code=code, name=name)
        db.add(role)
        db.flush()
    return role


def _make_admin(client: TestClient, test_engine, username: str = "rootadmin") -> tuple[str, int]:
    """注册用户并直接赋 admin 角色，返回 (token, user_id)。"""
    uid = _make_user(client, test_engine, username)
    token = login(client, username).json()["access_token"]
    with _session(test_engine) as db:
        user = db.get(User, uid)
        admin = _get_or_create_role(db, "admin", "系统管理员")
        user.roles = [admin]
        db.commit()
    return token, uid


def test_user_list_requires_admin(client: TestClient, test_engine) -> None:
    # 普通用户无权访问用户列表
    _make_user(client, test_engine, "plain")
    token = login(client, "plain").json()["access_token"]
    resp = client.get("/api/v1/users", headers=_auth(token))
    assert resp.status_code == 403

    # 管理员可以访问
    admin_token, _ = _make_admin(client, test_engine, "boss")
    resp = client.get("/api/v1/users", headers=_auth(admin_token))
    assert resp.status_code == 200
    usernames = {u["username"] for u in resp.json()}
    assert "plain" in usernames
    assert "boss" in usernames


def test_admin_can_change_roles(client: TestClient, test_engine) -> None:
    admin_token, _ = _make_admin(client, test_engine, "boss")
    uid = _make_user(client, test_engine, "plain")

    # 预置 editor 角色，否则 API 按 code 查角色会落空
    with _session(test_engine) as db:
        _get_or_create_role(db, "editor", "知识库编辑")
        db.commit()

    resp = client.patch(
        f"/api/v1/users/{uid}/roles",
        json={"roles": ["editor"]},
        headers=_auth(admin_token),
    )
    assert resp.status_code == 200
    assert resp.json()["roles"] == ["editor"]

    # 校验落库
    with _session(test_engine) as db:
        user = db.get(User, uid)
        assert [r.code for r in user.roles] == ["editor"]


def test_admin_cannot_demote_self(client: TestClient, test_engine) -> None:
    admin_token, admin_id = _make_admin(client, test_engine, "boss")
    resp = client.patch(
        f"/api/v1/users/{admin_id}/roles",
        json={"roles": ["user"]},
        headers=_auth(admin_token),
    )
    assert resp.status_code == 400
    assert "管理员" in resp.json()["detail"]


def test_admin_can_deactivate_user(client: TestClient, test_engine) -> None:
    admin_token, _ = _make_admin(client, test_engine, "boss")
    uid = _make_user(client, test_engine, "plain")

    resp = client.patch(
        f"/api/v1/users/{uid}/status",
        json={"is_active": False},
        headers=_auth(admin_token),
    )
    assert resp.status_code == 200
    assert resp.json()["is_active"] is False

    # 停用后该用户无法再访问受保护接口
    plain_token = login(client, "plain").json()["access_token"]
    me = client.get("/api/v1/auth/me", headers=_auth(plain_token))
    assert me.status_code == 401


def test_metrics_requires_admin(client: TestClient, test_engine) -> None:
    # 普通用户被拒
    _make_user(client, test_engine, "plain")
    token = login(client, "plain").json()["access_token"]
    assert client.get("/api/v1/metrics/summary", headers=_auth(token)).status_code == 403

    # 管理员放行
    admin_token, _ = _make_admin(client, test_engine, "boss")
    resp = client.get("/api/v1/metrics/summary", headers=_auth(admin_token))
    assert resp.status_code == 200


def test_kb_write_requires_editor_or_admin(client: TestClient, test_engine) -> None:
    # 普通用户创建知识库被拒
    _make_user(client, test_engine, "plain")
    token = login(client, "plain").json()["access_token"]
    resp = client.post(
        "/api/v1/kb", json={"name": "x", "description": ""}, headers=_auth(token)
    )
    assert resp.status_code == 403

    # 编辑可创建
    _make_admin(client, test_engine, "boss")
    _make_user(client, test_engine, "edit")
    ed_token = login(client, "edit").json()["access_token"]
    with _session(test_engine) as db:
        ed = db.scalar(select(User).where(User.username == "edit"))
        ed.roles = [_get_or_create_role(db, "editor", "知识库编辑")]
        db.commit()
    resp = client.post(
        "/api/v1/kb", json={"name": "mykb", "description": ""}, headers=_auth(ed_token)
    )
    assert resp.status_code == 201
