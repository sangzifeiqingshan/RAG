"""清理 Milvus 中的孤儿向量：kb_id 或 doc_id 在 MySQL 中无记录的残留行。

背景：早期 `scripts/ingest.py` 会绕过知识库记录直接向 Milvus 写入向量，
产生了一批 MySQL 里不存在的知识库（如 `kb_course_rag` 的 12 条历史向量）。
这些孤儿向量无法通过产品链路触达，但脚本类调用在未指定 kb_ids 时（现已失败关闭）
仍可能捞到它们，污染检索与评测口径。

判定规则（满足任一即视为孤儿）：
  1. kb_id 不在 `knowledge_bases` 表中；
  2. doc_id 不在 `documents` 表中。

安全约定：默认只扫描不删除（`--dry-run` 为默认行为），需显式 `--apply` 才真正删除。

用法：
    uv run python -m scripts.clean_orphans
    uv run python -m scripts.clean_orphans --apply
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.core.db import SessionLocal  # noqa: E402
from app.models.kb import Document, KnowledgeBase  # noqa: E402
from app.services.ingest.indexer import MilvusIndexer  # noqa: E402
from app.services.ingest.orphans import classify_orphans  # noqa: E402
from sqlalchemy import select  # noqa: E402


def load_known_ids() -> tuple[set[str], set[str]]:
    """返回 MySQL 中合法的 (kb_ids, doc_ids) 集合。"""
    with SessionLocal() as session:
        kb_ids = set(session.scalars(select(KnowledgeBase.kb_id)).all())
        doc_ids = set(session.scalars(select(Document.doc_id)).all())
    return kb_ids, doc_ids


def scan_orphans(indexer: MilvusIndexer) -> dict[str, list[str]]:
    """扫描 Milvus，按 (kb_id, doc_id) 分组返回孤儿向量。"""
    if not indexer.exists():
        return {}

    rows = indexer.client.query(
        collection_name=indexer.collection,
        filter='chunk_id != ""',
        output_fields=["chunk_id", "kb_id", "doc_id"],
        limit=16384,
        consistency_level="Strong",
    )

    kb_ids, doc_ids = load_known_ids()
    return classify_orphans(rows, kb_ids, doc_ids)


def delete_orphans(indexer: MilvusIndexer, orphans: dict[str, list[str]]) -> int:
    """按 chunk_id 主键删除孤儿向量，返回删除总数。"""
    total = 0
    for chunk_ids in orphans.values():
        total += indexer.delete_chunk_ids(chunk_ids)
    return total


def main() -> int:
    parser = argparse.ArgumentParser(description="清理 Milvus 孤儿向量")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="真正删除；默认只扫描（dry-run）",
    )
    args = parser.parse_args()

    indexer = MilvusIndexer()
    try:
        if not indexer.exists():
            print(f"集合 {indexer.collection} 不存在，无需清理。")
            return 0

        orphans = scan_orphans(indexer)
        total = sum(len(chunk_ids) for chunk_ids in orphans.values())

        print(f"集合 {indexer.collection} 总行数：{indexer.count()}")
        print(f"发现孤儿向量 {total} 条，分布在 {len(orphans)} 个知识库：")
        for kb_id, chunk_ids in orphans.items():
            print(f"  kb_id={kb_id:<24} {len(chunk_ids):>4} 条")

        if not total:
            print("没有孤儿向量。")
            return 0

        if not args.apply:
            print("\n[预览] 未执行删除。确认后加 --apply 真正清理。")
            return 0

        deleted = delete_orphans(indexer, orphans)
        print(f"\n已删除 {deleted} 条孤儿向量。")
        print(f"集合 {indexer.collection} 剩余行数：{indexer.count()}")
        return 0
    finally:
        indexer.close()


if __name__ == "__main__":
    raise SystemExit(main())
