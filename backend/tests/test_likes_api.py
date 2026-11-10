"""点赞记录（answer_likes）接口集成测试。"""

from __future__ import annotations

import pytest
from app.core.cache import peek_captcha
from app.models.conversation import Conversation, Message
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

PASSWORD = "Passw0rd123"


def _captcha(client: TestClient) -> tuple[str, str]:
    payload = client.get("/api/v1/auth/captcha").json()
    return payload["captcha_id"], peek_captcha(payload["captcha_id"]) or ""


def _register_and_login(client: TestClient, username: str) -> dict[str, str]:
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
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _user_id(client: TestClient, auth: dict[str, str]) -> int:
    resp = client.get("/api/v1/auth/me", headers=auth)
    assert resp.status_code == 200, resp.text
    return int(resp.json()["id"])


def _seed_turn(
    db: Session,
    user_id: int,
    question: str = "年休假有几天",
    answer: str = "累计工作满一年不满三年的，年休假五天。[[1]]",
    session_id: str = "cs_like_test",
) -> int:
    """直接落库一轮问答，返回回答消息 ID（绕开需要调用大模型的流式接口）。"""
    db.add(
        Conversation(
            session_id=session_id,
            user_id=user_id,
            title="年休假咨询",
            kb_ids="kb_test",
        )
    )
    db.flush()
    db.add(Message(session_id=session_id, role="user", content=question))
    row = Message(session_id=session_id, role="assistant", content=answer)
    db.add(row)
    db.commit()
    return row.id


@pytest.fixture
def auth(client: TestClient) -> dict[str, str]:
    return _register_and_login(client, "likeuser")


def test_like_is_recorded_and_listed(client: TestClient, auth: dict, db_session: Session) -> None:
    uid = _user_id(client, auth)
    message_id = _seed_turn(db_session, uid)

    resp = client.post(f"/api/v1/messages/{message_id}/feedback", json={"value": 1}, headers=auth)
    assert resp.status_code == 200, resp.text
    assert resp.json()["feedback"] == 1

    listed = client.get("/api/v1/likes", headers=auth)
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["total"] == 1
    item = body["items"][0]
    assert item["message_id"] == message_id
    assert item["session_id"] == "cs_like_test"
    assert item["session_title"] == "年休假咨询"
    # 问题从同会话前一条用户消息回填，回答冗余存正文
    assert item["question"] == "年休假有几天"
    assert "五天" in item["answer"]


def test_like_is_idempotent(client: TestClient, auth: dict, db_session: Session) -> None:
    uid = _user_id(client, auth)
    message_id = _seed_turn(db_session, uid)

    for _ in range(3):
        client.post(f"/api/v1/messages/{message_id}/feedback", json={"value": 1}, headers=auth)

    body = client.get("/api/v1/likes", headers=auth).json()
    assert body["total"] == 1, "重复点赞不应产生多条记录"


def test_cancel_like_removes_row(client: TestClient, auth: dict, db_session: Session) -> None:
    uid = _user_id(client, auth)
    message_id = _seed_turn(db_session, uid)
    client.post(f"/api/v1/messages/{message_id}/feedback", json={"value": 1}, headers=auth)

    client.post(f"/api/v1/messages/{message_id}/feedback", json={"value": 0}, headers=auth)
    assert client.get("/api/v1/likes", headers=auth).json()["total"] == 0

    # 再点一次赞，然后直接删除点赞记录，消息上的评价标记应同步清空
    client.post(f"/api/v1/messages/{message_id}/feedback", json={"value": 1}, headers=auth)
    like_id = client.get("/api/v1/likes", headers=auth).json()["items"][0]["id"]
    assert client.delete(f"/api/v1/likes/{like_id}", headers=auth).status_code == 204

    rows = client.get("/api/v1/sessions/cs_like_test/messages", headers=auth).json()
    assistant = [row for row in rows if row["role"] == "assistant"][0]
    assert assistant["feedback"] == 0


def test_dislike_does_not_create_like(client: TestClient, auth: dict, db_session: Session) -> None:
    uid = _user_id(client, auth)
    message_id = _seed_turn(db_session, uid)

    resp = client.post(f"/api/v1/messages/{message_id}/feedback", json={"value": -1}, headers=auth)
    assert resp.status_code == 200
    assert client.get("/api/v1/likes", headers=auth).json()["total"] == 0


def test_like_list_supports_keyword_and_paging(
    client: TestClient, auth: dict, db_session: Session
) -> None:
    uid = _user_id(client, auth)
    first = _seed_turn(db_session, uid, question="年休假有几天", session_id="cs_like_a")
    second = _seed_turn(
        db_session,
        uid,
        question="报销多久内提交",
        answer="费用发生后三十个自然日内提交。",
        session_id="cs_like_b",
    )
    for message_id in (first, second):
        client.post(f"/api/v1/messages/{message_id}/feedback", json={"value": 1}, headers=auth)

    assert client.get("/api/v1/likes", headers=auth).json()["total"] == 2

    hits = client.get("/api/v1/likes", params={"keyword": "报销"}, headers=auth).json()
    assert hits["total"] == 1
    assert hits["items"][0]["question"] == "报销多久内提交"

    page = client.get("/api/v1/likes", params={"limit": 1, "offset": 1}, headers=auth).json()
    assert page["total"] == 2
    assert len(page["items"]) == 1


def test_like_list_is_scoped_to_owner(client: TestClient, auth: dict, db_session: Session) -> None:
    uid = _user_id(client, auth)
    message_id = _seed_turn(db_session, uid)
    client.post(f"/api/v1/messages/{message_id}/feedback", json={"value": 1}, headers=auth)
    like_id = client.get("/api/v1/likes", headers=auth).json()["items"][0]["id"]

    other = _register_and_login(client, "likeother")
    assert client.get("/api/v1/likes", headers=other).json()["total"] == 0
    assert client.delete(f"/api/v1/likes/{like_id}", headers=other).status_code == 403
