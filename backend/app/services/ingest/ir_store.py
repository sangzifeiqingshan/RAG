"""IR 落盘：`data/ir/{doc_id}.json`，原子写入 + 大小上限。

为什么单独存文件而不是塞数据库：
- IR 体积大（含 bbox、表格单元格），入库存 TEXT 会让迁移与备份变重；
- 只读为主，按 doc_id 一文件，天然好清理；
- MySQL 只存"块级检索字段"，完整 IR 留在文件里（见 IR 文档第六节）。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from app.services.ingest.ir.schema import DocumentIR
from app.services.ingest.ir.serializer import from_json, to_json

DEFAULT_ROOT = Path("data/ir")
DEFAULT_MAX_BYTES = 20 * 1024 * 1024  # 单份 IR 上限 20MB


class IRStore:
    def __init__(self, root: str | Path | None = None, *, max_bytes: int = DEFAULT_MAX_BYTES) -> None:
        self.root = Path(root) if root is not None else DEFAULT_ROOT
        self.root = self.root.resolve()
        self.max_bytes = max_bytes
        self.saved = 0
        self.skipped_too_large = 0

    def path_for(self, document_id: str) -> Path:
        if not document_id:
            raise ValueError("document_id 不能为空")
        safe = document_id.replace("/", "_").replace("\\", "_").replace("..", "_")
        return self.root / f"{safe}.json"

    def save(self, ir: DocumentIR) -> Path | None:
        """写盘；超过上限则跳过并返回 None（不抛异常，避免阻断入库）。"""
        payload = to_json(ir)
        size = len(payload.encode("utf-8"))
        if size > self.max_bytes:
            self.skipped_too_large += 1
            return None

        target = self.path_for(ir.document_id)
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_suffix(".json.tmp")
        temp.write_text(payload, encoding="utf-8")
        os.replace(temp, target)  # 原子替换，避免读到半截 JSON
        self.saved += 1
        return target

    def load(self, document_id: str) -> DocumentIR | None:
        path = self.path_for(document_id)
        if not path.is_file():
            return None
        try:
            return from_json(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, KeyError, TypeError):
            return None

    def exists(self, document_id: str) -> bool:
        return self.path_for(document_id).is_file()

    def delete(self, document_id: str) -> bool:
        path = self.path_for(document_id)
        if not path.is_file():
            return False
        path.unlink()
        return True

    def list_documents(self, limit: int = 0) -> list[str]:
        if not self.root.exists():
            return []
        ids = sorted(path.stem for path in self.root.glob("*.json"))
        return ids[:limit] if limit else ids

    @property
    def stats(self) -> dict[str, int]:
        return {"saved": self.saved, "skipped_too_large": self.skipped_too_large}
