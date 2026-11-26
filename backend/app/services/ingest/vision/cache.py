"""视觉结果缓存：按图片内容 hash 跨文档复用，避免同一张图反复花钱。

存储：单个 JSON 文件（小规模足够）；写入失败只记 warning，不影响主流程。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(slots=True)
class CacheEntry:
    description: str
    model: str
    at: str = ""


class VisionCache:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._data: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._data = raw
        except Exception:  # noqa: BLE001 - 缓存损坏不应阻断
            self._data = {}

    def get(self, digest: str) -> CacheEntry | None:
        item = self._data.get(digest)
        if not isinstance(item, dict) or not item.get("description"):
            return None
        return CacheEntry(
            description=str(item.get("description", "")),
            model=str(item.get("model", "")),
            at=str(item.get("at", "")),
        )

    def put(self, digest: str, description: str, model: str) -> None:
        if not digest or not description:
            return
        self._data[digest] = {"description": description, "model": model}
        self.flush()

    def flush(self) -> bool:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(
                json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            return True
        except OSError:
            return False

    def __len__(self) -> int:
        return len(self._data)
