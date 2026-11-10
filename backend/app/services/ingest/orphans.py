"""孤儿向量判定：识别 Milvus 中在 MySQL 里无对应知识库或文档记录的残留行。

早期 `scripts/ingest.py` 会绕过知识库记录直接向 Milvus 写入，产生孤儿向量。
本模块把判定逻辑抽成纯函数，供清理脚本与单元测试复用，不依赖任何基础设施。
"""

from __future__ import annotations

from collections import defaultdict


def classify_orphans(rows: list[dict], kb_ids: set[str], doc_ids: set[str]) -> dict[str, list[str]]:
    """孤儿判定纯函数。

    满足任一条件即视为孤儿：
      1. `kb_id` 不在合法知识库集合中；
      2. `doc_id` 不在合法文档集合中。

    返回 {kb_id: [chunk_id, ...]}，按知识库分组，供展示与按集合维度删除使用。
    """
    orphans: dict[str, list[str]] = defaultdict(list)
    for row in rows:
        if row.get("kb_id") in kb_ids and row.get("doc_id") in doc_ids:
            continue
        orphans[row.get("kb_id") or "(空)"].append(row["chunk_id"])
    return dict(orphans)
