"""推荐问题服务与接口测试（不联网）。"""

from __future__ import annotations

import pytest
from app.core.cache import peek_captcha
from app.models.conversation import Conversation, Message
from app.services import suggest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

PASSWORD = "Passw0rd123"


def test_cold_suggestions_are_diverse_and_sized() -> None:
    items = suggest.cold_suggestions(4)
    assert len(items) == 4
    assert len(set(items)) == 4
    for item in items:
        assert item in suggest.ALL_COLD
        assert item.endswith("？")


def test_cold_suggestions_are_randomised() -> None:
    heads = {suggest.cold_suggestions(4)[0] for _ in range(40)}
    assert len(heads) > 1, "冷启动推荐应当是随机的"


def test_clean_lines_strips_numbering_and_dedupes() -> None:
    raw = "1. 年休假可以跨年结转吗？\n2、病假工资怎么算？\n- 年休假可以跨年结转吗\n问题：这些都不是问题"
    items = suggest._clean_lines(raw, 5)
    assert items == ["年休假可以跨年结转吗？", "病假工资怎么算？"]


def test_clean_lines_skips_too_long() -> None:
    items = suggest._clean_lines("这是一个非常长的问题" * 10, 3)
    assert items == []


def test_contextual_suggestions_parses_model_output(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        suggest,
        "complete",
        lambda *a, **kw: "1. 病假需要哪些材料？\n2. 年休假没休完怎么办？",
    )
    items = suggest.contextual_suggestions([{"role": "user", "content": "请假流程"}], 4)
    assert items == ["病假需要哪些材料？", "年休假没休完怎么办？"]


def test_contextual_suggestions_falls_back_on_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*args, **kwargs):
        raise RuntimeError("429 too many requests")

    monkeypatch.setattr(suggest, "complete", boom)
    assert suggest.contextual_suggestions([{"role": "user", "content": "请假"}], 4) == []


def test_contextual_suggestions_without_history() -> None:
    assert suggest.contextual_suggestions([], 4) == []


def test_cached_contextual_calls_model_once(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []

    def fake(*args, **kwargs):
        calls.append(1)
        return "年休假能结转到次年吗？"

    monkeypatch.setattr(suggest, "complete", fake)
    suggest.clear_cache()
    history = [{"role": "user", "content": "年休假"}]
    first = suggest.cached_contextual("cs_a", 7, history, 4)
    second = suggest.cached_contextual("cs_a", 7, history, 4)
    assert first == second == ["年休假能结转到次年吗？"]
    assert len(calls) == 1


# ---------------- 接口层 ----------------


def _captcha(client: TestClient) -> tuple[str, str]:
    payload = client.get("/api/v1/auth/captcha").json()
    return payload["captcha_id"], peek_captcha(payload["captcha_id"]) or ""


def _auth(client: TestClient, username: str) -> dict[str, str]:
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


def test_suggestions_endpoint_cold_start(client: TestClient) -> None:
    auth = _auth(client, "suggestuser")
    resp = client.get("/api/v1/chat/suggestions", headers=auth)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["source"] == "cold"
    assert len(body["items"]) == 4


def test_suggestions_endpoint_uses_context(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    auth = _auth(client, "suggestctx")
    uid = client.get("/api/v1/auth/me", headers=auth).json()["id"]

    db_session.add(Conversation(session_id="cs_sug", user_id=uid, title="请假咨询", kb_ids="kb"))
    db_session.flush()
    db_session.add(Message(session_id="cs_sug", role="user", content="年休假有几天"))
    db_session.add(Message(session_id="cs_sug", role="assistant", content="累计工作满一年五天。"))
    db_session.commit()

    monkeypatch.setattr(suggest, "complete", lambda *a, **kw: "年休假可以结转到明年吗？")
    suggest.clear_cache()

    resp = client.get("/api/v1/chat/suggestions", params={"session_id": "cs_sug"}, headers=auth)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["source"] == "context"
    assert body["items"] == ["年休假可以结转到明年吗？"]


def test_suggestions_endpoint_falls_back_when_model_fails(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    auth = _auth(client, "suggestfail")
    uid = client.get("/api/v1/auth/me", headers=auth).json()["id"]

    db_session.add(Conversation(session_id="cs_sug2", user_id=uid, title="报销", kb_ids="kb"))
    db_session.flush()
    db_session.add(Message(session_id="cs_sug2", role="user", content="报销时限"))
    db_session.commit()

    def boom(*args, **kwargs):
        raise RuntimeError("upstream 500")

    monkeypatch.setattr(suggest, "complete", boom)
    suggest.clear_cache()

    resp = client.get("/api/v1/chat/suggestions", params={"session_id": "cs_sug2"}, headers=auth)
    assert resp.status_code == 200, resp.text
    assert resp.json()["source"] == "cold"
    assert len(resp.json()["items"]) == 4


def test_suggestions_endpoint_rejects_foreign_session(
    client: TestClient, db_session: Session
) -> None:
    auth = _auth(client, "suggestown")
    uid = client.get("/api/v1/auth/me", headers=auth).json()["id"]
    db_session.add(Conversation(session_id="cs_sug3", user_id=uid, title="其他", kb_ids="kb"))
    db_session.commit()

    other = _auth(client, "suggestother")
    resp = client.get("/api/v1/chat/suggestions", params={"session_id": "cs_sug3"}, headers=other)
    assert resp.status_code == 404
