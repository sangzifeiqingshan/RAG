"""标准问答对（FAQ）接口集成测试。"""

from __future__ import annotations

import pytest
from app.core.cache import peek_captcha
from fastapi.testclient import TestClient

PASSWORD = "Passw0rd123"


def _captcha(client: TestClient) -> tuple[str, str]:
    payload = client.get("/api/v1/auth/captcha").json()
    return payload["captcha_id"], peek_captcha(payload["captcha_id"]) or ""


def register_and_login(client: TestClient, username: str) -> str:
    captcha_id, code = _captcha(client)
    client.post(
        "/api/v1/auth/register",
        json={
            "username": username,
            "password": PASSWORD,
            "confirm_password": PASSWORD,
            "captcha_id": captcha_id,
            "captcha_code": code,
        },
    )
    captcha_id, code = _captcha(client)
    resp = client.post(
        "/api/v1/auth/login",
        json={
            "username": username,
            "password": PASSWORD,
            "captcha_id": captcha_id,
            "captcha_code": code,
        },
    )
    assert resp.status_code == 200, resp.text
    _promote_to_admin(username)
    return resp.json()["access_token"]


def _promote_to_admin(username: str) -> None:
    """FAQ 增删改属写操作，需 admin/editor，注册后提为 admin。"""
    from app.core.db import open_session
    from app.models.user import Role, User
    from sqlalchemy import select

    with open_session() as db:
        user = db.scalar(select(User).where(User.username == username))
        assert user is not None
        admin = db.scalar(select(Role).where(Role.code == "admin"))
        if admin is None:
            admin = Role(code="admin", name="系统管理员")
            db.add(admin)
            db.flush()
        user.roles = [admin]
        db.commit()


def create_kb(client: TestClient, auth: dict, name: str) -> dict:
    resp = client.post("/api/v1/kb", json={"name": name}, headers=auth)
    assert resp.status_code == 201, resp.text
    return resp.json()


@pytest.fixture
def auth(client: TestClient) -> dict[str, str]:
    token = register_and_login(client, "faquser")
    return {"Authorization": f"Bearer {token}"}


def test_faq_crud_roundtrip(client: TestClient, auth: dict) -> None:
    kb = create_kb(client, auth, "FAQ知识库")

    # 创建
    resp = client.post(
        f"/api/v1/kb/{kb['kb_id']}/faqs",
        json={"question": "数据库连接超时怎么排查", "answer": "先看连接池，再看慢查询。"},
        headers=auth,
    )
    assert resp.status_code == 201, resp.text
    faq = resp.json()
    assert faq["question"] == "数据库连接超时怎么排查"
    assert faq["enabled"] is True

    # 列表
    listed = client.get(f"/api/v1/kb/{kb['kb_id']}/faqs", headers=auth).json()
    assert [item["id"] for item in listed] == [faq["id"]]

    # 编辑
    resp = client.patch(
        f"/api/v1/faqs/{faq['id']}",
        json={"answer": "更新后的答案", "enabled": False},
        headers=auth,
    )
    assert resp.status_code == 200
    assert resp.json()["answer"] == "更新后的答案"
    assert resp.json()["enabled"] is False

    # 删除
    assert client.delete(f"/api/v1/faqs/{faq['id']}", headers=auth).status_code == 204
    assert client.get(f"/api/v1/kb/{kb['kb_id']}/faqs", headers=auth).json() == []


def test_faq_requires_own_kb(client: TestClient, auth: dict) -> None:
    kb = create_kb(client, auth, "我的库")
    other = register_and_login(client, "faqintruder")

    resp = client.post(
        f"/api/v1/kb/{kb['kb_id']}/faqs",
        json={"question": "问题", "answer": "答案"},
        headers={"Authorization": f"Bearer {other}"},
    )
    assert resp.status_code == 400


def test_faq_cannot_update_foreign(client: TestClient, auth: dict) -> None:
    kb = create_kb(client, auth, "库A")
    faq = client.post(
        f"/api/v1/kb/{kb['kb_id']}/faqs",
        json={"question": "问题", "answer": "答案"},
        headers=auth,
    ).json()

    other = register_and_login(client, "faqforeign")
    resp = client.patch(
        f"/api/v1/faqs/{faq['id']}",
        json={"answer": "篡改"},
        headers={"Authorization": f"Bearer {other}"},
    )
    assert resp.status_code == 400
    assert "无权" in resp.json()["detail"]


def test_faq_empty_question_rejected(client: TestClient, auth: dict) -> None:
    kb = create_kb(client, auth, "库B")
    resp = client.post(
        f"/api/v1/kb/{kb['kb_id']}/faqs",
        json={"question": "", "answer": "答案"},
        headers=auth,
    )
    assert resp.status_code == 422
