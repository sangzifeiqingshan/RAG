"""批量入库任务（ingest_jobs）接口测试。"""

from __future__ import annotations

import time

import pytest
from app.core.cache import peek_captcha
from fastapi.testclient import TestClient

PASSWORD = "Passw0rd123"
TERMINAL = {"done", "partial", "failed"}


def _captcha(client: TestClient) -> tuple[str, str]:
    payload = client.get("/api/v1/auth/captcha").json()
    return payload["captcha_id"], peek_captcha(payload["captcha_id"]) or ""


def _login(client: TestClient, username: str) -> dict[str, str]:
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
    """创建入库任务属写操作，需 admin/editor，注册后提为 admin。"""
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


def _create_kb(client: TestClient, auth: dict[str, str], name: str = "任务知识库") -> str:
    resp = client.post("/api/v1/kb", json={"name": name, "description": "任务测试"}, headers=auth)
    assert resp.status_code == 201, resp.text
    return resp.json()["kb_id"]


DOC_A = """# 差旅标准

住宿费按职级与城市分级限额报销，超出部分由个人承担。
交通费市内凭票实报实销，单日上限一百元。
"""

DOC_B = """# 会议管理

会议室通过办公系统预订，单次预订不超过四小时。
预订后十五分钟内未使用的，系统自动释放该时段。
"""


def _create_job(client: TestClient, auth: dict[str, str], kb_id: str, files: list[tuple[str, str]]):
    multipart = [
        ("files", (name, content.encode("utf-8"), "text/markdown")) for name, content in files
    ]
    return client.post(
        f"/api/v1/kb/{kb_id}/documents/jobs",
        files=multipart,
        data={"chunk_size": "300", "chunk_overlap": "60", "retrieval_mode": "hybrid"},
        headers=auth,
    )


def _wait_job(client: TestClient, auth: dict[str, str], kb_id: str, job_id: str) -> dict:
    for _ in range(180):
        resp = client.get(f"/api/v1/kb/{kb_id}/documents/jobs/{job_id}", headers=auth)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        if body["status"] in TERMINAL:
            return body
        time.sleep(0.5)
    raise AssertionError("入库任务超时未完成")


def test_create_job_returns_immediately_and_finishes(client: TestClient) -> None:
    auth = _login(client, "job_ok")
    kb_id = _create_kb(client, auth)

    resp = _create_job(client, auth, kb_id, [("差旅标准.md", DOC_A), ("会议管理.md", DOC_B)])
    assert resp.status_code == 202, resp.text
    created = resp.json()
    assert created["status"] in {"pending", "running"}
    assert created["total"] == 2
    assert created["done"] == 0

    job = _wait_job(client, auth, kb_id, created["job_id"])
    assert job["status"] == "done"
    assert job["succeeded"] == 2
    assert job["failed"] == 0
    assert job["done"] == 2
    assert job["finished_at"]

    items = job["items"]
    assert [item["filename"] for item in items] == ["差旅标准.md", "会议管理.md"]
    assert all(item["status"] == "ok" for item in items)
    assert all(item["child_count"] > 0 for item in items)
    assert all(item["doc_id"] for item in items)

    docs = client.get(f"/api/v1/kb/{kb_id}/documents", headers=auth).json()
    assert isinstance(docs, list)
    names = {row["filename"] for row in docs}
    assert {"差旅标准.md", "会议管理.md"} <= names


def test_job_marks_partial_when_one_file_fails(client: TestClient) -> None:
    auth = _login(client, "job_partial")
    kb_id = _create_kb(client, auth, "部分失败库")

    resp = _create_job(
        client,
        auth,
        kb_id,
        [("正常.md", DOC_A), ("不支持.xyz", "binary-ish")],
    )
    assert resp.status_code == 202, resp.text
    job = _wait_job(client, auth, kb_id, resp.json()["job_id"])

    assert job["status"] == "partial"
    assert job["succeeded"] == 1
    assert job["failed"] == 1
    by_name = {item["filename"]: item for item in job["items"]}
    assert by_name["正常.md"]["status"] == "ok"
    assert by_name["不支持.xyz"]["status"] == "failed"
    assert "不支持的文件类型" in by_name["不支持.xyz"]["error"]


def test_job_is_isolated_between_users(client: TestClient) -> None:
    auth_a = _login(client, "job_owner")
    kb_id = _create_kb(client, auth_a, "私有库")
    job_id = _create_job(client, auth_a, kb_id, [("私有.md", DOC_A)]).json()["job_id"]
    _wait_job(client, auth_a, kb_id, job_id)

    auth_b = _login(client, "job_other")
    resp = client.get(f"/api/v1/kb/{kb_id}/documents/jobs/{job_id}", headers=auth_b)
    assert resp.status_code == 404


def test_job_list_returns_recent_jobs(client: TestClient) -> None:
    auth = _login(client, "job_list")
    kb_id = _create_kb(client, auth, "任务列表库")
    job_id = _create_job(client, auth, kb_id, [("列表.md", DOC_A)]).json()["job_id"]
    _wait_job(client, auth, kb_id, job_id)

    rows = client.get(f"/api/v1/kb/{kb_id}/documents/jobs?limit=5", headers=auth).json()
    assert len(rows) == 1
    assert rows[0]["job_id"] == job_id
    assert rows[0]["status"] == "done"


def test_job_requires_files(client: TestClient) -> None:
    auth = _login(client, "job_empty")
    kb_id = _create_kb(client, auth, "空任务库")
    resp = client.post(
        f"/api/v1/kb/{kb_id}/documents/jobs",
        files=[("files", ("x.md", b"", "text/markdown"))],
        headers=auth,
    )
    # 空文件不是「没有文件」，会进入任务并在后台判为失败，这里只要求接口不 500
    assert resp.status_code in {202, 400}


@pytest.mark.parametrize("bad_kb", ["kb_not_exists"])
def test_job_rejects_unknown_kb(client: TestClient, bad_kb: str) -> None:
    auth = _login(client, "job_nokb")
    resp = _create_job(client, auth, bad_kb, [("a.md", DOC_A)])
    # 知识库不存在统一走 _fail → 400（与其余知识库接口保持一致）
    assert resp.status_code == 400
    assert "知识库" in resp.json()["detail"]
