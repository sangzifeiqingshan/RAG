"""日志模块：同时输出到控制台与文件。

- logs/app.log   全量日志，10MB 轮转，保留 7 天
- logs/error.log 仅 ERROR 及以上，10MB 轮转，保留 30 天
"""

from __future__ import annotations

import sys
from pathlib import Path

from loguru import logger

_CONSOLE_FORMAT = (
    "<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | "
    "<level>{level: <8}</level> | "
    "<cyan>{name}</cyan>:<cyan>{line}</cyan> - <level>{message}</level>"
)
_FILE_FORMAT = (
    "{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <8} | {process.id} | "
    "{name}:{function}:{line} - {message}"
)

_configured = False


def setup_logging(level: str = "INFO", log_dir: Path | str = "logs", force: bool = False) -> None:
    """初始化日志。重复调用直接返回，force=True 时重建 sink。"""
    global _configured
    if _configured and not force:
        return

    directory = Path(log_dir)
    directory.mkdir(parents=True, exist_ok=True)

    logger.remove()
    logger.add(
        sys.stdout,
        level=level,
        format=_CONSOLE_FORMAT,
        colorize=True,
        backtrace=False,
        diagnose=False,
    )
    logger.add(
        directory / "app.log",
        level=level,
        format=_FILE_FORMAT,
        rotation="10 MB",
        retention="7 days",
        encoding="utf-8",
        enqueue=True,
        backtrace=False,
        diagnose=False,
    )
    logger.add(
        directory / "error.log",
        level="ERROR",
        format=_FILE_FORMAT,
        rotation="10 MB",
        retention="30 days",
        encoding="utf-8",
        enqueue=True,
        backtrace=True,
        diagnose=False,
    )
    _configured = True


def get_logger(name: str):
    """获取绑定模块名的 logger。"""
    return logger.bind(module=name)


__all__ = ["setup_logging", "get_logger", "logger"]
