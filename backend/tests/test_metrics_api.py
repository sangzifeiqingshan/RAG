"""运行指标（qa_events）聚合接口测试。"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from app.core.cache import peek_captcha
from app.models.metrics import QaEvent
from app.models.user import User
from app.services import metrics as metrics_service
from fastapi.testclient import TestClient
from sqlalchemy import select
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
    _promote_to_admin(username)
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def _promote_to_admin(username: str) -> None:
    """指标接口仅管理员可见，注册后把用户提为 admin。"""
    from app.core.db import open_session
    from app.models.user import Role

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


def _user_id(db_session: Session, username: str) -> int:
    row = db_session.scalar(select(User).where(User.username == username))
    assert row is not None
    return row.id


def test_summary_empty_returns_zeros(client: TestClient) -> None:
    auth = _register_and_login(client, "metrics_empty")
    resp = client.get("/api/v1/metrics/summary?days=7", headers=auth)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] == 0
    assert body["refusal_rate"] == 0.0
    assert body["fast_ratio"] == 0.0
    assert body["latency"] == {"avg": 0, "p50": 0, "p95": 0}
    assert len(body["daily"]) == 7
    assert body["by_source"] == []
    assert body["top_questions"] == []


def test_summary_aggregates_sources_and_rates(client: TestClient, db_session: Session) -> None:
    auth = _register_and_login(client, "metrics_agg")
    user_id = _user_id(db_session, "metrics_agg")

    metrics_service.record(
        user_id=user_id,
        question="年假有几天",
        answer_from="faq",
        total_ms=100,
        coverage=0.0,
    )
    metrics_service.record(
        user_id=user_id,
        question="年假有几天",
        answer_from="cache",
        total_ms=200,
        coverage=0.0,
    )
    metrics_service.record(
        user_id=user_id,
        question="出差住宿标准",
        answer_from="rag",
        retrieval_ms=300,
        total_ms=300,
        context_count=8,
        rerank_top1=0.82,
        coverage=0.9,
    )
    metrics_service.record(
        user_id=user_id,
        question="公司股票代码",
        answer_from="refuse",
        total_ms=400,
        refused=True,
        refused_by="retrieval",
        unsourced=True,
    )

    body = client.get("/api/v1/metrics/summary?days=7", headers=auth).json()
    assert body["total"] == 4
    assert body["fast_hits"] == 2
    assert body["fast_ratio"] == 0.5
    assert body["refused"] == 1
    assert body["refusal_rate"] == 0.25
    assert body["unsourced"] == 1
    assert body["unsourced_rate"] == 0.25
    # 只有 rag 那条带覆盖率，均值即该值
    assert body["avg_coverage"] == 0.9
    # 4 个时延 [100,200,300,400]，线性插值 p95 = 385
    assert body["latency"]["p95"] == 385
    assert body["latency"]["p50"] == 250
    assert body["retrieval_latency"]["p50"] == 300

    sources = {item["source"]: item for item in body["by_source"]}
    assert sources["faq"]["count"] == 1
    assert sources["rag"]["ratio"] == 0.25
    # 出现过的通道才返回，未出现的 chitchat 不应占位
    assert "chitchat" not in sources

    assert body["top_questions"][0] == {"question": "年假有几天", "count": 2}
    assert body["daily"][-1]["total"] == 4


def test_summary_reports_first_token_separately(client: TestClient, db_session: Session) -> None:
    """首字与总耗时要分开统计：前者是用户盯着转圈的时长，后者含出字。"""
    auth = _register_and_login(client, "metrics_ttft")
    user_id = _user_id(db_session, "metrics_ttft")

    for first, total in ((800, 6000), (1200, 9000), (0, 300)):
        metrics_service.record(
            user_id=user_id,
            question="出差住宿标准",
            answer_from="rag",
            retrieval_ms=400,
            first_token_ms=first,
            total_ms=total,
        )

    body = client.get("/api/v1/metrics/summary?days=7", headers=auth).json()
    # 0 表示没测到首字（如缓存通道），不参与分位计算
    assert body["first_token_latency"]["p50"] == 1000
    assert body["first_token_latency"]["avg"] == 1000
    assert body["latency"]["p50"] == 6000


def test_summary_isolated_between_users(client: TestClient, db_session: Session) -> None:
    auth_a = _register_and_login(client, "metrics_a")
    user_a = _user_id(db_session, "metrics_a")
    metrics_service.record(user_id=user_a, question="工资几号发", answer_from="faq")

    auth_b = _register_and_login(client, "metrics_b")
    body_b = client.get("/api/v1/metrics/summary", headers=auth_b).json()
    assert body_b["total"] == 0

    body_a = client.get("/api/v1/metrics/summary", headers=auth_a).json()
    assert body_a["total"] == 1


def test_summary_excludes_events_outside_window(client: TestClient, db_session: Session) -> None:
    auth = _register_and_login(client, "metrics_window")
    user_id = _user_id(db_session, "metrics_window")

    old = QaEvent(
        user_id=user_id,
        question="很久以前的问题",
        answer_from="rag",
        intent="rag",
        kb_ids="[]",
        total_ms=1200,
        created_at=datetime.now() - timedelta(days=30),
    )
    db_session.add(old)
    db_session.commit()

    metrics_service.record(user_id=user_id, question="今天的问题", answer_from="faq")

    recent = client.get("/api/v1/metrics/summary?days=7", headers=auth).json()
    assert recent["total"] == 1
    assert recent["top_questions"][0]["question"] == "今天的问题"

    wide = client.get("/api/v1/metrics/summary?days=60", headers=auth).json()
    assert wide["total"] == 2


def test_summary_rejects_invalid_days(client: TestClient) -> None:
    auth = _register_and_login(client, "metrics_days")
    assert client.get("/api/v1/metrics/summary?days=0", headers=auth).status_code == 422
    assert client.get("/api/v1/metrics/summary?days=91", headers=auth).status_code == 422


def test_summary_requires_auth(client: TestClient) -> None:
    assert client.get("/api/v1/metrics/summary").status_code == 401


@pytest.mark.parametrize(
    ("values", "q", "expected"),
    [
        ([], 0.95, 0),
        ([42], 0.95, 42),
        ([1, 2, 3, 4, 5], 0.5, 3),
        ([10, 20], 0.95, 20),
    ],
)
def test_percentile(values: list[int], q: float, expected: int) -> None:
    assert metrics_service.percentile(values, q) == expected


def _create_kb(client: TestClient, auth: dict[str, str], name: str) -> str:
    resp = client.post("/api/v1/kb", json={"name": name, "description": "指标测试"}, headers=auth)
    assert resp.status_code == 201, resp.text
    return resp.json()["kb_id"]


def test_kb_breakdown_attributes_each_kb(client: TestClient, db_session: Session) -> None:
    auth = _register_and_login(client, "metrics_kb")
    user_id = _user_id(db_session, "metrics_kb")
    kb1 = _create_kb(client, auth, "制度库")
    kb2 = _create_kb(client, auth, "产品库")

    metrics_service.record(user_id=user_id, question="工资几号发", answer_from="faq", kb_ids=[kb1])
    metrics_service.record(
        user_id=user_id,
        question="招投标流程",
        answer_from="rag",
        kb_ids=[kb1],
        retrieval_ms=500,
        total_ms=2000,
        coverage=0.8,
    )
    # 同时挂两个库的问答，两个库各计一次
    metrics_service.record(
        user_id=user_id,
        question="保修政策",
        answer_from="rag",
        kb_ids=[kb1, kb2],
        total_ms=1000,
        coverage=1.0,
    )

    rows = client.get("/api/v1/metrics/kbs?days=7", headers=auth).json()
    by_id = {row["kb_id"]: row for row in rows}
    assert set(by_id) == {kb1, kb2}

    assert by_id[kb1]["total"] == 3
    assert by_id[kb1]["faq_hits"] == 1
    assert by_id[kb1]["rag_hits"] == 2
    assert by_id[kb1]["kb_name"] == "制度库"
    assert by_id[kb1]["avg_coverage"] == 0.9

    assert by_id[kb2]["total"] == 1
    assert by_id[kb2]["rag_hits"] == 1

    # 按总量倒序，制度库在前
    assert rows[0]["kb_id"] == kb1


def test_kb_breakdown_is_user_scoped(client: TestClient, db_session: Session) -> None:
    auth_a = _register_and_login(client, "metrics_kb_a")
    user_a = _user_id(db_session, "metrics_kb_a")
    kb_a = _create_kb(client, auth_a, "A 的库")
    metrics_service.record(user_id=user_a, question="问题", answer_from="rag", kb_ids=[kb_a])

    auth_b = _register_and_login(client, "metrics_kb_b")
    assert client.get("/api/v1/metrics/kbs", headers=auth_b).json() == []


def test_summary_lists_faq_candidates_from_rag(client: TestClient, db_session: Session) -> None:
    auth = _register_and_login(client, "metrics_cand")
    user_id = _user_id(db_session, "metrics_cand")

    metrics_service.record(user_id=user_id, question="工资几号发", answer_from="faq")
    metrics_service.record(user_id=user_id, question="招投标流程", answer_from="rag", coverage=0.9)
    metrics_service.record(user_id=user_id, question="招投标流程", answer_from="rag", coverage=0.9)
    metrics_service.record(
        user_id=user_id, question="股票代码", answer_from="refuse", refused=True, unsourced=True
    )

    body = client.get("/api/v1/metrics/summary?days=7", headers=auth).json()
    assert body["faq_hits"] == 1
    assert body["cache_hits"] == 0
    assert body["fast_hits"] == 1
    # 只有走大模型且正常作答的才算候选，拒答与 FAQ 命中都不算
    assert body["faq_candidates"] == [{"question": "招投标流程", "count": 2}]
