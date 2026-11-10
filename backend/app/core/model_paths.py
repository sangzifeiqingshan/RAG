"""模型路径解析：优先使用本地 models/ 目录，缺失时回退到远端仓库 ID。"""

from __future__ import annotations

from pathlib import Path

from app.core.settings import get_settings

_REQUIRED_MARKERS = ("config.json",)


def short_name(model_name: str) -> str:
    """'BAAI/bge-m3' -> 'bge-m3'。"""
    return model_name.rstrip("/").rsplit("/", 1)[-1]


def local_dir(model_name: str) -> Path:
    return get_settings().models_dir / short_name(model_name)


def is_local(model_name: str) -> bool:
    target = local_dir(model_name)
    return all((target / marker).is_file() for marker in _REQUIRED_MARKERS)


def model_path(model_name: str) -> str:
    """返回可直接传给 FlagEmbedding / sentence-transformers 的路径。

    本地目录存在且含 config.json 时返回绝对路径，否则返回原始仓库 ID。
    """
    if is_local(model_name):
        return str(local_dir(model_name).resolve())
    return model_name
