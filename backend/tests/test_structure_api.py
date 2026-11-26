"""结构预览 API 测试（SQLite + 依赖覆盖，不需要 MySQL）。"""

from __future__ import annotations

import pytest
from app.core.db import Base, get_db
from app.core.security import create_access_token
from app.main import create_app
from app.models.kb import Document, KnowledgeBase
from app.models.user import User
from app.services.ingest.ir import (
    BBox,
    DocumentBlock,
    DocumentIR,
    ImageBlock,
    TableBlock,
    TableCell,
)
from app.services.ingest.persist import activate_version, save_parse_artifacts
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool


def make_ir(doc_id: str = "d1") -> DocumentIR:
    table = TableBlock(
        table_id=f"{doc_id}:p1:t1",
        page_no=1,
        caption="住宿标准",
        headers=[["职级", "标准"]],
        rows=[["员工", "300元"]],
        cells=[TableCell(0, 0, "员工"), TableCell(0, 1, "300元")],
        structure_confidence=0.9,
    )
    image = ImageBlock(
        image_id=f"{doc_id}:p1:i1",
        image_path="data/images/aa/x.png",
        image_hash="hash1",
        page_no=1,
        vision_description="三步审批流程图",
        vision_model="qwen3-vl-plus",
    )
    return DocumentIR(
        document_id=doc_id,
        filename="a.pdf",
        file_type="pdf",
        page_count=2,
        parser_name="pdf_layout",
        parser_version="2.0.0",
        blocks=[
            DocumentBlock(
                block_id=f"{doc_id}:p1:h1",
                document_id=doc_id,
                page_no=1,
                block_type="title",
                text="差旅制度",
                reading_order=1,
                bbox=BBox(10, 10, 200, 30, 595, 842),
            ),
            DocumentBlock(
                block_id=f"{doc_id}:p1:t1",
                document_id=doc_id,
                page_no=1,
                block_type="table",
                text="职级 | 标准",
                section_path=["差旅制度"],
                reading_order=2,
                metadata={"table": table},
            ),
            DocumentBlock(
                block_id=f"{doc_id}:p1:i1",
                document_id=doc_id,
                page_no=1,
                block_type="image",
                text="",
                section_path=["差旅制度"],
                reading_order=3,
                metadata={"image": image},
            ),
        ],
    )


@pytest.fixture()
def api(tmp_path):
    # TestClient 在另一个线程跑应用，必须用 StaticPool 共用同一个连接，
    # 否则 :memory: 库会按连接隔离，端点看到的是一张空库
    engine = create_engine(
        "sqlite://",
        future=True,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    session = factory()

    owner = User(username="owner", password_hash="x", is_active=True)
    other = User(username="other", password_hash="x", is_active=True)
    session.add_all([owner, other])
    session.commit()

    session.add(KnowledgeBase(kb_id="kb1", name="制度库", owner_id=owner.id))
    session.add(
        Document(
            doc_id="d1",
            kb_id="kb1",
            owner_id=owner.id,
            filename="a.pdf",
            stored_path="x/a.pdf",
            doc_type="pdf",
            page_count=2,
        )
    )
    session.commit()

    save_parse_artifacts(session, make_ir("d1"), version=1)
    activate_version(session, "d1", 1, parser_name="pdf_layout", parser_version="2.0.0")
    session.commit()

    tokens = {
        "owner": create_access_token(owner.id, owner.username),
        "other": create_access_token(other.id, other.username),
    }

    app = create_app()

    def override_db():
        yield session

    app.dependency_overrides[get_db] = override_db
    client = TestClient(app)  # 不用 with：避免触发 lifespan 去连真实 MySQL
    yield client, tokens, session

    client.close()
    session.close()


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_structure_returns_counts_and_active_version(api) -> None:
    client, tokens, _ = api
    resp = client.get("/api/v1/documents/d1/structure", headers=auth(tokens["owner"]))

    assert resp.status_code == 200
    data = resp.json()
    assert data["doc_id"] == "d1"
    assert data["filename"] == "a.pdf"
    assert data["version"] == 1
    assert data["active_version"] == 1
    assert data["counts"] == {"blocks": 3, "tables": 1, "images": 1}
    assert data["blocks"][0]["block_type"] == "title"
    assert data["blocks"][0]["bbox"]["page_width"] == 595
    assert data["tables"][0]["rows"] == [["员工", "300元"]]
    assert data["images"][0]["vision_model"] == "qwen3-vl-plus"


def test_structure_requires_auth(api) -> None:
    client, _, _ = api
    assert client.get("/api/v1/documents/d1/structure").status_code == 401


def test_structure_hides_other_users_document(api) -> None:
    client, tokens, _ = api
    resp = client.get("/api/v1/documents/d1/structure", headers=auth(tokens["other"]))
    assert resp.status_code == 404


def test_structure_unknown_version_returns_empty(api) -> None:
    client, tokens, _ = api
    resp = client.get(
        "/api/v1/documents/d1/structure", params={"version": 9}, headers=auth(tokens["owner"])
    )

    assert resp.status_code == 200
    data = resp.json()
    assert data["version"] == 9
    assert data["counts"] == {"blocks": 0, "tables": 0, "images": 0}


def test_table_endpoint_hit_and_miss(api) -> None:
    client, tokens, _ = api
    hit = client.get("/api/v1/documents/d1/tables/d1:p1:t1", headers=auth(tokens["owner"]))
    assert hit.status_code == 200
    assert hit.json()["headers"] == [["职级", "标准"]]

    miss = client.get("/api/v1/documents/d1/tables/nope", headers=auth(tokens["owner"]))
    assert miss.status_code == 404


def test_image_endpoint_returns_vision_fields(api) -> None:
    client, tokens, _ = api
    resp = client.get("/api/v1/documents/d1/images/d1:p1:i1", headers=auth(tokens["owner"]))

    assert resp.status_code == 200
    data = resp.json()
    assert data["vision_description"] == "三步审批流程图"
    assert data["image_hash"] == "hash1"


def test_rollback_switches_active_version(api) -> None:
    """先写入并激活 v2，再回滚到 v1。"""
    from app.services.ingest.persist import activate_version, save_parse_artifacts

    client, tokens, session = api
    save_parse_artifacts(session, make_ir("d1"), version=2)
    activate_version(session, "d1", 2)
    session.commit()

    assert client.get("/api/v1/documents/d1/structure", headers=auth(tokens["owner"])).json()[
        "active_version"
    ] == 2

    resp = client.post(
        "/api/v1/documents/d1/rollback", params={"version": 1}, headers=auth(tokens["owner"])
    )
    assert resp.status_code == 200
    assert resp.json()["active_version"] == 1
    assert resp.json()["changed"] is True

    after = client.get("/api/v1/documents/d1/structure", headers=auth(tokens["owner"]))
    assert after.json()["active_version"] == 1


def test_rollback_missing_version_is_404(api) -> None:
    client, tokens, _ = api
    resp = client.post(
        "/api/v1/documents/d1/rollback", params={"version": 9}, headers=auth(tokens["owner"])
    )
    assert resp.status_code == 404


def test_rollback_requires_auth(api) -> None:
    client, _, _ = api
    assert (
        client.post("/api/v1/documents/d1/rollback", params={"version": 1}).status_code == 401
    )


