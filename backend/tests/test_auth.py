"""鉴权接口集成测试：验证码、注册、登录、账号锁定。"""

from __future__ import annotations

from app.core.cache import peek_captcha
from fastapi.testclient import TestClient

PASSWORD = "Passw0rd123"


def fetch_captcha(client: TestClient) -> tuple[str, str]:
    response = client.get("/api/v1/auth/captcha")
    assert response.status_code == 200
    payload = response.json()
    code = peek_captcha(payload["captcha_id"])
    assert code, "验证码未写入 Redis"
    return payload["captcha_id"], code


def register(client: TestClient, username: str = "alice", password: str = PASSWORD):
    captcha_id, code = fetch_captcha(client)
    return client.post(
        "/api/v1/auth/register",
        json={
            "username": username,
            "password": password,
            "confirm_password": password,
            "captcha_id": captcha_id,
            "captcha_code": code,
        },
    )


def login(client: TestClient, username: str = "alice", password: str = PASSWORD):
    captcha_id, code = fetch_captcha(client)
    return client.post(
        "/api/v1/auth/login",
        json={
            "username": username,
            "password": password,
            "captcha_id": captcha_id,
            "captcha_code": code,
        },
    )


def test_captcha_returns_png(client: TestClient) -> None:
    response = client.get("/api/v1/auth/captcha")
    assert response.status_code == 200
    body = response.json()
    assert body["image"].startswith("data:image/png;base64,")
    assert body["expires_in"] > 0
    assert len(body["captcha_id"]) == 32


def test_register_success_and_me(client: TestClient) -> None:
    response = register(client)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["username"] == "alice"
    assert body["access_token"]

    me = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {body['access_token']}"},
    )
    assert me.status_code == 200
    assert me.json()["username"] == "alice"
    assert me.json()["roles"] == ["user"]


def test_register_password_mismatch(client: TestClient) -> None:
    captcha_id, code = fetch_captcha(client)
    response = client.post(
        "/api/v1/auth/register",
        json={
            "username": "bob",
            "password": PASSWORD,
            "confirm_password": "Passw0rd999",
            "captcha_id": captcha_id,
            "captcha_code": code,
        },
    )
    assert response.status_code == 400
    assert "不一致" in response.json()["detail"]


def test_register_wrong_captcha(client: TestClient) -> None:
    captcha_id, _ = fetch_captcha(client)
    response = client.post(
        "/api/v1/auth/register",
        json={
            "username": "bob",
            "password": PASSWORD,
            "confirm_password": PASSWORD,
            "captcha_id": captcha_id,
            "captcha_code": "ZZZZ",
        },
    )
    assert response.status_code == 400
    assert "验证码" in response.json()["detail"]


def test_captcha_is_single_use(client: TestClient) -> None:
    captcha_id, code = fetch_captcha(client)
    payload = {
        "username": "carol",
        "password": PASSWORD,
        "confirm_password": PASSWORD,
        "captcha_id": captcha_id,
        "captcha_code": code,
    }
    first = client.post("/api/v1/auth/register", json=payload)
    assert first.status_code == 201

    payload["username"] = "dave"
    second = client.post("/api/v1/auth/register", json=payload)
    assert second.status_code == 400
    assert "验证码" in second.json()["detail"]


def test_register_duplicate_username(client: TestClient) -> None:
    assert register(client, "alice").status_code == 201
    duplicate = register(client, "alice")
    assert duplicate.status_code == 409
    assert "已存在" in duplicate.json()["detail"]


def test_register_invalid_username(client: TestClient) -> None:
    captcha_id, code = fetch_captcha(client)
    response = client.post(
        "/api/v1/auth/register",
        json={
            "username": "1bad",
            "password": PASSWORD,
            "confirm_password": PASSWORD,
            "captcha_id": captcha_id,
            "captcha_code": code,
        },
    )
    assert response.status_code == 422


def test_register_weak_password(client: TestClient) -> None:
    captcha_id, code = fetch_captcha(client)
    response = client.post(
        "/api/v1/auth/register",
        json={
            "username": "weak",
            "password": "abcdefgh",
            "confirm_password": "abcdefgh",
            "captcha_id": captcha_id,
            "captcha_code": code,
        },
    )
    assert response.status_code == 422


def test_login_success(client: TestClient) -> None:
    assert register(client).status_code == 201
    response = login(client)
    assert response.status_code == 200
    assert response.json()["access_token"]


def test_login_wrong_password(client: TestClient) -> None:
    assert register(client).status_code == 201
    response = login(client, password="WrongPass1")
    assert response.status_code == 401
    assert "用户名或密码错误" in response.json()["detail"]


def test_login_unknown_user(client: TestClient) -> None:
    response = login(client, username="nobody")
    assert response.status_code == 401


def test_login_lock_after_max_failures(client: TestClient) -> None:
    assert register(client).status_code == 201

    for _ in range(4):
        assert login(client, password="WrongPass1").status_code == 401

    fifth = login(client, password="WrongPass1")
    assert fifth.status_code == 423
    assert "锁定" in fifth.json()["detail"]

    blocked = login(client)
    assert blocked.status_code == 423


def test_me_without_token(client: TestClient) -> None:
    assert client.get("/api/v1/auth/me").status_code == 401


def test_me_with_invalid_token(client: TestClient) -> None:
    response = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": "Bearer not-a-real-token"},
    )
    assert response.status_code == 401
