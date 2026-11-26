"""初始化数据库：建库、建表、写入内置角色。

用法：
    uv run python -m scripts.init_db
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import pymysql  # noqa: E402
from app.core.db import Base, SessionLocal, engine  # noqa: E402
from app.core.logging import get_logger, setup_logging  # noqa: E402
from app.core.settings import get_settings  # noqa: E402
from app.models.conversation import Conversation, Message  # noqa: E402,F401  注册元数据
from app.models.document import ParentChunk  # noqa: E402,F401  注册元数据
from app.models.faq import FaqPair  # noqa: E402,F401  注册元数据
from app.models.ingest_job import IngestJob, IngestJobItem  # noqa: E402,F401  注册元数据
from app.models.kb import Document, DocumentChunk, KnowledgeBase  # noqa: E402,F401  注册元数据
from app.models.like import AnswerLike  # noqa: E402,F401  注册元数据
from app.models.metrics import QaEvent  # noqa: E402,F401  注册元数据
from app.models.parsing import (  # noqa: E402,F401  注册解析产物表
    DocumentBlockRow,
    DocumentImageRow,
    DocumentParseStateRow,
    DocumentTableRow,
)
from app.models.user import Role  # noqa: E402
from sqlalchemy import select  # noqa: E402

SEED_ROLES = (
    ("admin", "系统管理员"),
    ("editor", "知识库编辑"),
    ("user", "普通用户"),
)


def ensure_database() -> None:
    cfg = get_settings()
    conn = pymysql.connect(
        host=cfg.mysql.host,
        port=cfg.mysql.port,
        user=cfg.mysql.user,
        password=cfg.mysql.password.get_secret_value(),
        connect_timeout=5,
    )
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"CREATE DATABASE IF NOT EXISTS `{cfg.mysql.database}` "
                "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
        conn.commit()
    finally:
        conn.close()


def create_tables() -> list[str]:
    Base.metadata.create_all(engine)
    return sorted(Base.metadata.tables)


def ensure_columns() -> list[str]:
    """给已存在的表补上模型里新增的列。

    `create_all` 只建缺失的表，不会改已有表结构。项目没引 Alembic，
    这里做最小可用的「加列」迁移：只加不改不删，加列时用模型里的
    server_default，保证 NOT NULL 列在已有数据上也能补成功。
    """
    from sqlalchemy import inspect, text
    from sqlalchemy.schema import CreateColumn

    inspector = inspect(engine)
    existing = set(inspector.get_table_names())
    added: list[str] = []

    for table in Base.metadata.sorted_tables:
        if table.name not in existing:
            continue
        have = {column["name"] for column in inspector.get_columns(table.name)}
        missing = [column for column in table.columns if column.name not in have]
        if not missing:
            continue
        with engine.begin() as conn:
            for column in missing:
                ddl = CreateColumn(column).compile(dialect=engine.dialect)
                conn.execute(text(f"ALTER TABLE `{table.name}` ADD COLUMN {ddl}"))
                added.append(f"{table.name}.{column.name}")
    return added


def seed_roles() -> list[str]:
    created: list[str] = []
    with SessionLocal() as session:
        for code, name in SEED_ROLES:
            if session.scalar(select(Role).where(Role.code == code)) is None:
                session.add(Role(code=code, name=name))
                created.append(code)
        session.commit()
    return created


def main() -> int:
    cfg = get_settings()
    setup_logging(cfg.log_level, cfg.log_dir, force=True)
    log = get_logger("scripts.init_db")

    ensure_database()
    log.info("数据库就绪：{}:{}/{}", cfg.mysql.host, cfg.mysql.port, cfg.mysql.database)

    tables = create_tables()
    log.info("数据表就绪：{}", ", ".join(tables))

    added = ensure_columns()
    log.info("新增列：{}", ", ".join(added) if added else "无")

    created = seed_roles()
    log.info("内置角色写入：{}", ", ".join(created) if created else "已存在，跳过")

    print(f"数据库 {cfg.mysql.database} 初始化完成，表：{', '.join(tables)}")
    if added:
        print(f"补列：{', '.join(added)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
