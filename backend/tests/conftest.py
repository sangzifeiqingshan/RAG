"""pytest 全局夹具：独立测试库、应用客户端、数据清理。"""

from __future__ import annotations

from collections.abc import Iterator

import pymysql
import pytest
from app.core.db import Base, SessionLocal, get_db, set_session_factory
from app.core.settings import AppSettings
from app.main import app
from app.models.conversation import Conversation, Message  # noqa: F401  注册元数据
from app.models.document import ParentChunk  # noqa: F401  注册元数据
from app.models.faq import FaqPair  # noqa: F401  注册元数据
from app.models.ingest_job import IngestJob, IngestJobItem  # noqa: F401  注册元数据
from app.models.kb import Document, DocumentChunk, KnowledgeBase  # noqa: F401  注册元数据
from app.models.like import AnswerLike  # noqa: F401  注册元数据
from app.models.metrics import QaEvent  # noqa: F401  注册元数据
from app.models.parsing import (  # noqa: F401  注册解析产物表
    DocumentBlockRow,
    DocumentImageRow,
    DocumentParseStateRow,
    DocumentTableRow,
)
from app.models.user import KbPermission, Role, User, UserRole  # noqa: F401  注册元数据
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker

TEST_DB = "agentic_rag_test"


@pytest.fixture(scope="session")
def test_engine():
    cfg = AppSettings()
    password = cfg.mysql.password.get_secret_value()

    conn = pymysql.connect(
        host=cfg.mysql.host,
        port=cfg.mysql.port,
        user=cfg.mysql.user,
        password=password,
        connect_timeout=5,
    )
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"CREATE DATABASE IF NOT EXISTS `{TEST_DB}` "
                "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
        conn.commit()
    finally:
        conn.close()

    url = (
        f"mysql+pymysql://{cfg.mysql.user}:{password}"
        f"@{cfg.mysql.host}:{cfg.mysql.port}/{TEST_DB}?charset=utf8mb4"
    )
    engine = create_engine(url, pool_pre_ping=True, future=True)
    Base.metadata.create_all(engine)

    yield engine

    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture
def db_session(test_engine) -> Iterator[Session]:
    factory = sessionmaker(bind=test_engine, expire_on_commit=False)
    session = factory()
    try:
        yield session
    finally:
        session.close()


def _truncate_all(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("SET FOREIGN_KEY_CHECKS=0"))
        for table in reversed(Base.metadata.sorted_tables):
            conn.execute(text(f"TRUNCATE TABLE `{table.name}`"))
        conn.execute(text("SET FOREIGN_KEY_CHECKS=1"))


@pytest.fixture
def client(test_engine) -> Iterator[TestClient]:
    _truncate_all(test_engine)
    factory = sessionmaker(bind=test_engine, expire_on_commit=False)

    def override_get_db() -> Iterator[Session]:
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_get_db
    # 流式生成器内部自行开会话落库，这里把它也指向测试库
    set_session_factory(factory)
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()
        set_session_factory(SessionLocal)
