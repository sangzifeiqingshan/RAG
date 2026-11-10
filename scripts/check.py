"""MVP 动作 1 验收脚本：加载配置层与任务描述文件，打印关键参数。

用法：
    uv run python -m scripts.check
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.core.logging import get_logger, setup_logging  # noqa: E402
from app.core.settings import get_settings  # noqa: E402
from app.schemas.task_spec import SpecValidationError  # noqa: E402


def main() -> int:
    cfg = get_settings()
    setup_logging(cfg.log_level, cfg.log_dir, force=True)
    log = get_logger("scripts.check")

    try:
        spec = cfg.spec
    except SpecValidationError as exc:
        log.error("任务描述文件校验失败\n{}", exc)
        return 2

    log.info("Python {} | env={}", sys.version.split()[0], cfg.env)

    print("=" * 64)
    print(f"task_id              : {spec.task_id}")
    print(f"generator.model      : {spec.generator.model}")
    print(f"generator.stream     : {spec.generator.stream}")
    print(f"retriever.mode       : {spec.retriever.mode}")
    print(f"retriever.fusion     : {spec.retriever.fusion} (k={spec.retriever.rrf_k})")
    print(f"reranker.model       : {spec.reranker.model}")
    print(
        f"chunk_strategy       : {spec.chunk_strategy.type} "
        f"child={spec.chunk_strategy.child_size} parent={spec.chunk_strategy.parent_size}"
    )
    print(f"citation_required    : {spec.citation_required}")
    print(
        f"access_control       : {spec.access_control.model} "
        f"({spec.access_control.filter_injection})"
    )
    print(f"milvus.collection    : {cfg.collection_name}")
    print(f"llm.configured       : {cfg.llm.configured}")
    print("=" * 64)

    log.info("配置层自检通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
