"""模型路径解析单元测试。"""

from __future__ import annotations

from app.core.model_paths import is_local, local_dir, model_path, short_name
from app.core.settings import get_settings


def test_short_name_extracts_last_segment() -> None:
    assert short_name("BAAI/bge-m3") == "bge-m3"
    assert short_name("BAAI/bge-reranker-v2-m3") == "bge-reranker-v2-m3"
    assert short_name("bge-m3") == "bge-m3"
    assert short_name("BAAI/bge-m3/") == "bge-m3"


def test_local_dir_under_models_root() -> None:
    cfg = get_settings()
    assert local_dir("BAAI/bge-m3") == cfg.models_dir / "bge-m3"


def test_unknown_model_falls_back_to_repo_id() -> None:
    assert is_local("BAAI/definitely-not-downloaded") is False
    assert model_path("BAAI/definitely-not-downloaded") == "BAAI/definitely-not-downloaded"
