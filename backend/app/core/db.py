"""数据库连接层（SQLAlchemy 2.0）。"""

from __future__ import annotations

from collections.abc import Callable, Iterator

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.settings import get_settings


class Base(DeclarativeBase):
    """所有 ORM 模型的基类。"""


def build_engine(url: str | None = None, echo: bool = False) -> Engine:
    cfg = get_settings()
    return create_engine(
        url or cfg.mysql.dsn,
        pool_pre_ping=True,
        pool_size=cfg.mysql.pool_size,
        pool_recycle=cfg.mysql.pool_recycle,
        pool_timeout=10,
        echo=echo,
        future=True,
    )


engine: Engine = build_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

_session_factory: Callable[[], Session] = SessionLocal


def set_session_factory(factory: Callable[[], Session]) -> None:
    """替换独立会话工厂。仅供测试把落库指向测试库，生产不要调用。"""
    global _session_factory
    _session_factory = factory


def open_session() -> Session:
    """打开一个脱离请求作用域的会话。

    流式响应下 `Depends(get_db)` 的会话在响应开始前就被回收，
    因此生成器内部要落库必须自己开会话。
    """
    return _session_factory()


def get_db() -> Iterator[Session]:
    """FastAPI 依赖：请求级数据库会话。"""
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
