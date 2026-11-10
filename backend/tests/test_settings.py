"""配置层单元测试。"""

from __future__ import annotations

from app.core.logging import setup_logging
from app.core.settings import AppSettings, get_settings
from loguru import logger


def test_default_generator_model() -> None:
    assert get_settings().generator.model == "qwen-max"


def test_collection_name() -> None:
    assert get_settings().collection_name == "kb_chunks_v1"


def test_spec_is_cached() -> None:
    cfg = get_settings()
    assert cfg.spec is cfg.spec


def test_nested_env_override(monkeypatch) -> None:
    monkeypatch.setenv("MYSQL__HOST", "10.0.0.9")
    monkeypatch.setenv("MYSQL__PORT", "3307")
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")
    cfg = AppSettings()
    assert cfg.mysql.host == "10.0.0.9"
    assert cfg.mysql.port == 3307
    assert cfg.log_level == "DEBUG"


def test_mysql_dsn_contains_database() -> None:
    cfg = AppSettings()
    assert "mysql+pymysql://" in cfg.mysql.dsn
    assert cfg.mysql.database in cfg.mysql.dsn


def test_milvus_uri() -> None:
    cfg = AppSettings()
    assert cfg.milvus.uri.startswith("http://")


def test_llm_key_fallback_to_dashscope_env(monkeypatch) -> None:
    monkeypatch.delenv("LLM__API_KEY", raising=False)
    monkeypatch.setenv("DASHSCOPE_API_KEY", "sk-fallback-123")
    cfg = AppSettings()
    assert cfg.llm.configured is True
    assert cfg.llm.api_key.get_secret_value() == "sk-fallback-123"


def test_llm_key_explicit_env_wins(monkeypatch) -> None:
    monkeypatch.setenv("DASHSCOPE_API_KEY", "sk-fallback-123")
    monkeypatch.setenv("LLM__API_KEY", "sk-explicit-456")
    cfg = AppSettings()
    assert cfg.llm.api_key.get_secret_value() == "sk-explicit-456"


def test_logging_writes_both_files(tmp_path) -> None:
    setup_logging("INFO", tmp_path, force=True)
    logger.info("配置层日志自检")
    logger.complete()

    app_log = tmp_path / "app.log"
    assert app_log.is_file()
    assert "配置层日志自检" in app_log.read_text(encoding="utf-8")


def test_error_log_only_captures_error(tmp_path) -> None:
    setup_logging("INFO", tmp_path, force=True)
    logger.warning("普通告警")
    logger.error("异常告警")
    logger.complete()

    error_log = tmp_path / "error.log"
    content = error_log.read_text(encoding="utf-8")
    assert "异常告警" in content
    assert "普通告警" not in content
