"""知识库、文档上传解析、分块管理接口集成测试。

`test_upload_parses_into_vector_store` 会真实写入 Milvus 并在结束时清理，
它对应的正是任务描述里「检查用户上传离线文件，是否能正常解析到向量数据库中」。
"""

from __future__ import annotations

import io
from urllib.parse import quote

import pytest
from app.core.cache import peek_captcha
from app.models.user import Role, User
from app.services.ingest.indexer import MilvusIndexer
from fastapi.testclient import TestClient
from sqlalchemy import select

PASSWORD = "Passw0rd123"


def _captcha(client: TestClient) -> tuple[str, str]:
    payload = client.get("/api/v1/auth/captcha").json()
    return payload["captcha_id"], peek_captcha(payload["captcha_id"]) or ""


def register_and_login(client: TestClient, username: str = "kbuser") -> str:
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
    response = client.post(
        "/api/v1/auth/login",
        json={
            "username": username,
            "password": PASSWORD,
            "captcha_id": captcha_id,
            "captcha_code": code,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def promote_to_admin(db_session, username: str = "kbuser") -> None:
    """把注册用户提升为 admin，满足知识库写操作与指标的权限要求。"""
    user = db_session.scalar(select(User).where(User.username == username))
    assert user is not None
    admin = db_session.scalar(select(Role).where(Role.code == "admin"))
    if admin is None:
        admin = Role(code="admin", name="系统管理员")
        db_session.add(admin)
        db_session.flush()
    user.roles = [admin]
    db_session.commit()


@pytest.fixture
def auth(client: TestClient, db_session) -> dict[str, str]:
    token = register_and_login(client)
    promote_to_admin(db_session)
    return {"Authorization": f"Bearer {token}"}


def create_kb(client: TestClient, auth: dict, name: str = "课程知识库") -> dict:
    response = client.post("/api/v1/kb", json={"name": name, "description": "测试用"}, headers=auth)
    assert response.status_code == 201, response.text
    return response.json()


SAMPLE = """# 混合检索

系统使用三路召回：稠密向量、稀疏向量与 BM25 关键词检索，三路结果通过 RRF 融合。
稠密向量负责语义匹配，稀疏向量负责词面权重，BM25 负责精确关键词命中。
融合之后进入交叉编码器精排，只保留与问题最相关的前若干条证据。

# 父子分块

子块用于建立向量索引，父块用于送进大模型。检索命中子块后回填其父块全文，
这样既能保证检索粒度足够细，又能让模型看到完整上下文。

# 增量更新

每个分块计算内容哈希，重新上传时只重写发生变化的块，未变化的块跳过向量化。
删除的块会留下墓碑，避免下次上传时被增量逻辑重新写回。

# 引用溯源

回答中的每条结论都要标注来源编号，编号对应检索到的证据块。
流式输出结束后解析编号，剔除越界编号并计算引用覆盖率。
"""


def upload(
    client: TestClient,
    auth: dict,
    kb_id: str,
    filename: str = "note.md",
    content: str | bytes = SAMPLE,
    chunk_size: int = 120,
    chunk_overlap: int = 20,
    content_type: str = "text/markdown",
):
    raw = content.encode("utf-8") if isinstance(content, str) else content
    return client.post(
        f"/api/v1/kb/{kb_id}/documents",
        headers=auth,
        files={"file": (filename, io.BytesIO(raw), content_type)},
        data={
            "chunk_size": str(chunk_size),
            "chunk_overlap": str(chunk_overlap),
            "retrieval_mode": "hybrid",
        },
    )


# ------------------------------------------------------------------ 知识库


def test_requires_authentication(client: TestClient) -> None:
    assert client.get("/api/v1/kb").status_code == 401


def test_create_and_list_kb(client: TestClient, auth: dict) -> None:
    kb = create_kb(client, auth)
    assert kb["name"] == "课程知识库"
    assert kb["doc_count"] == 0

    listed = client.get("/api/v1/kb", headers=auth).json()
    assert [item["kb_id"] for item in listed] == [kb["kb_id"]]


def test_duplicate_name_rejected(client: TestClient, auth: dict) -> None:
    create_kb(client, auth, "重复库")
    response = client.post("/api/v1/kb", json={"name": "重复库"}, headers=auth)
    assert response.status_code == 400
    assert "已存在" in response.json()["detail"]


def test_rename_kb(client: TestClient, auth: dict) -> None:
    kb = create_kb(client, auth)
    response = client.patch(f"/api/v1/kb/{kb['kb_id']}", json={"name": "改名后"}, headers=auth)
    assert response.status_code == 200
    assert response.json()["name"] == "改名后"


def test_other_user_cannot_access_kb(client: TestClient, auth: dict) -> None:
    kb = create_kb(client, auth)
    other = register_and_login(client, "intruder")
    response = client.get("/api/v1/kb", headers={"Authorization": f"Bearer {other}"})
    assert response.json() == []
    assert (
        client.get(
            f"/api/v1/kb/{kb['kb_id']}/documents", headers={"Authorization": f"Bearer {other}"}
        ).status_code
        == 400
    )


# ------------------------------------------------------------------ 上传


def test_upload_rejects_unsupported_type(client: TestClient, auth: dict) -> None:
    kb = create_kb(client, auth)
    response = upload(client, auth, kb["kb_id"], filename="bad.exe", content="MZ")
    assert response.status_code == 400
    assert "不支持的文件类型" in response.json()["detail"]


def test_upload_rejects_overlap_ge_chunk_size(client: TestClient, auth: dict) -> None:
    kb = create_kb(client, auth)
    response = upload(client, auth, kb["kb_id"], chunk_size=100, chunk_overlap=100)
    assert response.status_code == 400
    assert "重叠大小" in response.json()["detail"]


def test_upload_rejects_image_without_caption(client: TestClient, auth: dict) -> None:
    """图片在多模态 Caption 不可用时无法入库，应被明确拦截并给出真实原因。

    覆盖 docs/标定报告_阈值复验.md 缺陷 3：图片上传不应误导为「切块结果为空」，
    而应说明「多模态 Caption 未启用 / 视觉模型不可用」。
    """
    import base64

    from app.core.settings import get_settings

    kb = create_kb(client, auth)
    # 1x1 透明 PNG，仅用于让文件名带 .png 后缀触发图像解析分支
    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
    )

    # 强制关闭多模态，确保测试不依赖运行时是否配置了 DASHSCOPE_API_KEY
    get_settings().llm.multimodal_enabled = False
    try:
        response = upload(
            client,
            auth,
            kb["kb_id"],
            filename="photo.png",
            content=png,
            content_type="image/png",
        )
    finally:
        get_settings().llm.multimodal_enabled = True

    assert response.status_code == 400, response.text
    detail = response.json()["detail"]
    assert "描述文本" in detail


def test_upload_image_with_caption_succeeds(
    client: TestClient, auth: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """多模态可用时，图片应被描述成中文文本并正常入库、可检索。"""
    import base64
    from types import SimpleNamespace

    from app.services.ingest import caption

    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
    )
    monkeypatch.setattr(
        caption,
        "get_settings",
        lambda: SimpleNamespace(llm=SimpleNamespace(multimodal_enabled=True, configured=True)),
    )
    monkeypatch.setattr(
        caption,
        "caption_bytes",
        lambda data, suffix, model=None: "柱状图：各产品线收入，智能门锁系列最高",
    )

    kb = create_kb(client, auth)
    response = upload(
        client, auth, kb["kb_id"], filename="chart.png", content=png, content_type="image/png"
    )
    assert response.status_code == 201, response.text
    doc = response.json()["document"]
    assert doc["doc_type"] == "image"
    assert doc["child_count"] > 0

    chunks = client.get(f"/api/v1/documents/{doc['doc_id']}/chunks", headers=auth).json()
    assert "图片描述" in chunks["items"][0]["text"]

    client.delete(f"/api/v1/documents/{doc['doc_id']}", headers=auth)


def _batch_files(specs: list[tuple[str, bytes]]) -> list[tuple[str, tuple[str, io.BytesIO, str]]]:
    return [("files", (name, io.BytesIO(data), "application/octet-stream")) for name, data in specs]


def test_batch_upload_multiple_files(client: TestClient, auth: dict) -> None:
    """一次上传整个目录的多份文档，应全部入库。"""
    kb = create_kb(client, auth)
    specs = [
        (f"note{i}.md", f"# 文档 {i}\n\n这是第 {i} 份文档的正文内容。".encode())
        for i in range(1, 4)
    ]
    response = client.post(
        f"/api/v1/kb/{kb['kb_id']}/documents/batch",
        headers=auth,
        files=_batch_files(specs),
        data={"chunk_size": "120", "chunk_overlap": "20", "retrieval_mode": "hybrid"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 3
    assert body["succeeded"] == 3
    assert body["failed"] == 0
    assert all(item["ok"] for item in body["items"])

    docs = client.get(f"/api/v1/kb/{kb['kb_id']}/documents", headers=auth).json()
    assert len(docs) == 3
    for doc in docs:
        client.delete(f"/api/v1/documents/{doc['doc_id']}", headers=auth)


def test_batch_upload_reports_per_file_failure(client: TestClient, auth: dict) -> None:
    """单个文件不支持类型时，其余文件仍应入库，并逐条返回失败原因。"""
    kb = create_kb(client, auth)
    specs = [
        ("good.md", "# 标题\n\n这是可以正常解析的正文。".encode()),
        ("bad.exe", b"MZ"),
    ]
    response = client.post(
        f"/api/v1/kb/{kb['kb_id']}/documents/batch",
        headers=auth,
        files=_batch_files(specs),
        data={"chunk_size": "120", "chunk_overlap": "20", "retrieval_mode": "hybrid"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 2
    assert body["succeeded"] == 1
    assert body["failed"] == 1

    failed = next(item for item in body["items"] if not item["ok"])
    assert failed["filename"] == "bad.exe"
    assert "不支持" in failed["error"]

    for doc in client.get(f"/api/v1/kb/{kb['kb_id']}/documents", headers=auth).json():
        client.delete(f"/api/v1/documents/{doc['doc_id']}", headers=auth)


def test_upload_parses_into_vector_store(client: TestClient, auth: dict) -> None:
    """真实写入 Milvus，验证「上传 → 解析 → 向量化 → 可检索」。"""
    kb = create_kb(client, auth)
    response = upload(client, auth, kb["kb_id"])
    assert response.status_code == 201, response.text
    body = response.json()

    doc = body["document"]
    assert doc["status"] == "parsed"
    assert doc["child_count"] > 0
    assert body["written"] > 0

    docs = client.get(f"/api/v1/kb/{kb['kb_id']}/documents", headers=auth).json()
    assert [item["doc_id"] for item in docs] == [doc["doc_id"]]

    chunks = client.get(f"/api/v1/documents/{doc['doc_id']}/chunks", headers=auth).json()
    assert chunks["total"] == doc["child_count"]
    assert chunks["items"][0]["text"]

    # 向量库中确实存在该文档的行
    indexer = MilvusIndexer()
    try:
        hashes = indexer.existing_hashes(doc["doc_id"])
    finally:
        indexer.close()
    assert hashes, "向量库中没有该文档的分块"

    # 清理，避免污染真实集合
    assert client.delete(f"/api/v1/documents/{doc['doc_id']}", headers=auth).status_code == 204
    indexer = MilvusIndexer()
    try:
        assert indexer.existing_hashes(doc["doc_id"]) == {}
    finally:
        indexer.close()


def test_reupload_same_file_is_idempotent(client: TestClient, auth: dict) -> None:
    kb = create_kb(client, auth)
    first = upload(client, auth, kb["kb_id"]).json()
    second = upload(client, auth, kb["kb_id"]).json()

    assert first["document"]["doc_id"] == second["document"]["doc_id"]
    assert second["written"] == 0, "内容未变时不应重复写入向量"
    client.delete(f"/api/v1/documents/{first['document']['doc_id']}", headers=auth)


# ------------------------------------------------------------------ 分块


def test_edit_chunk_rebuilds_vector(client: TestClient, auth: dict) -> None:
    kb = create_kb(client, auth)
    doc = upload(client, auth, kb["kb_id"]).json()["document"]
    chunk = client.get(f"/api/v1/documents/{doc['doc_id']}/chunks", headers=auth).json()["items"][0]

    new_text = "编辑后的分块内容，用于验证重新向量化。"
    response = client.patch(
        f"/api/v1/chunks/{quote(chunk['chunk_id'], safe='')}", json={"text": new_text}, headers=auth
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["text"] == new_text
    assert body["edited"] is True

    client.delete(f"/api/v1/documents/{doc['doc_id']}", headers=auth)


def test_delete_chunk_leaves_tombstone(client: TestClient, auth: dict) -> None:
    kb = create_kb(client, auth)
    doc = upload(client, auth, kb["kb_id"]).json()["document"]
    page = client.get(f"/api/v1/documents/{doc['doc_id']}/chunks", headers=auth).json()
    target = page["items"][0]

    assert (
        client.delete(
            f"/api/v1/chunks/{quote(target['chunk_id'], safe='')}", headers=auth
        ).status_code
        == 204
    )

    after = client.get(f"/api/v1/documents/{doc['doc_id']}/chunks", headers=auth).json()
    assert after["total"] == page["total"] - 1
    assert target["chunk_id"] not in [item["chunk_id"] for item in after["items"]]

    # 再次上传同一文件时，已删除的块不能被增量逻辑写回
    again = upload(client, auth, kb["kb_id"]).json()
    assert again["document"]["child_count"] == page["total"] - 1

    client.delete(f"/api/v1/documents/{doc['doc_id']}", headers=auth)


# ------------------------------------------------------------------ 会话


def test_session_lifecycle(client: TestClient, auth: dict) -> None:
    created = client.post(
        "/api/v1/sessions",
        json={"title": "新对话", "kb_ids": ["kb_a"], "history_turns": 3},
        headers=auth,
    )
    assert created.status_code == 201
    session = created.json()
    assert session["kb_ids"] == ["kb_a"]

    renamed = client.patch(
        f"/api/v1/sessions/{session['session_id']}",
        json={"title": "项目提问", "temperature": 0.5},
        headers=auth,
    ).json()
    assert renamed["title"] == "项目提问"
    assert renamed["temperature"] == 0.5

    assert (
        client.get("/api/v1/sessions", headers=auth).json()[0]["session_id"]
        == session["session_id"]
    )
    assert (
        client.delete(f"/api/v1/sessions/{session['session_id']}", headers=auth).status_code == 204
    )
    assert client.get("/api/v1/sessions", headers=auth).json() == []


def test_chat_rejects_foreign_session(client: TestClient, auth: dict) -> None:
    other = register_and_login(client, "other")
    session = client.post(
        "/api/v1/sessions", json={"title": "别人的"}, headers={"Authorization": f"Bearer {other}"}
    ).json()
    response = client.post(
        "/api/v1/chat/stream",
        json={"query": "你好", "kb_ids": ["kb_a"], "session_id": session["session_id"]},
        headers=auth,
    )
    assert response.status_code == 404


def test_feedback_roundtrip(client: TestClient, auth: dict) -> None:
    """走真实链路产生消息：闲聊分支不调用大模型，可直接落库。"""
    session = client.post("/api/v1/sessions", json={"title": "反馈"}, headers=auth).json()

    with client.stream(
        "POST",
        "/api/v1/chat/stream",
        json={"query": "你好", "kb_ids": ["kb_a"], "session_id": session["session_id"]},
        headers=auth,
    ) as response:
        assert response.status_code == 200
        for _ in response.iter_lines():
            pass

    messages = client.get(f"/api/v1/sessions/{session['session_id']}/messages", headers=auth).json()
    assert [item["role"] for item in messages] == ["user", "assistant"]
    assert messages[0]["content"] == "你好"

    assistant_id = messages[1]["id"]
    response = client.post(
        f"/api/v1/messages/{assistant_id}/feedback",
        json={"value": -1, "note": "引用不对"},
        headers=auth,
    )
    assert response.status_code == 200, response.text
    assert response.json()["feedback"] == -1
    assert response.json()["feedback_note"] == "引用不对"


def test_delete_kb_removes_documents(client: TestClient, auth: dict) -> None:
    kb = create_kb(client, auth)
    upload(client, auth, kb["kb_id"])
    assert client.delete(f"/api/v1/kb/{kb['kb_id']}", headers=auth).status_code == 204
    assert client.get("/api/v1/kb", headers=auth).json() == []
