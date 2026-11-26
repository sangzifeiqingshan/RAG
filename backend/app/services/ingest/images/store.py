"""图片存储：内容寻址 + 天然去重。

路径规则：`{root}/{hash[:2]}/{hash}.{ext}`。
同一张图（字节完全相同）无论出现在哪份文档、哪一页，只落一次盘。
"""

from __future__ import annotations

import hashlib
from pathlib import Path

DEFAULT_ROOT = Path("data/images")
_SAFE_EXT = {"png", "jpg", "jpeg", "gif", "bmp", "webp"}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _normalize_ext(suffix: str) -> str:
    ext = (suffix or "png").lower().lstrip(".")
    if ext == "jpe":
        ext = "jpg"
    return ext if ext in _SAFE_EXT else "png"


class ImageStore:
    """按内容 hash 存图；返回绝对路径，供 IR 的 image_path 使用。"""

    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root) if root is not None else DEFAULT_ROOT
        self.root = self.root.resolve()
        self.saved = 0
        self.reused = 0

    def path_for(self, digest: str, suffix: str = "png") -> Path:
        return self.root / digest[:2] / f"{digest}.{_normalize_ext(suffix)}"

    def exists(self, digest: str, suffix: str = "png") -> bool:
        return self.path_for(digest, suffix).is_file()

    def save(self, data: bytes, suffix: str = "png") -> str:
        """写入（若已存在则直接复用），返回绝对路径字符串。"""
        if not data:
            raise ValueError("图片内容为空，拒绝落盘")
        digest = sha256_bytes(data)
        target = self.path_for(digest, suffix)
        if target.is_file():
            self.reused += 1
            return str(target)

        target.parent.mkdir(parents=True, exist_ok=True)
        # 先写临时文件再改名，避免半截文件被当成有效图片
        temp = target.with_suffix(target.suffix + ".tmp")
        temp.write_bytes(data)
        temp.replace(target)
        self.saved += 1
        return str(target)

    def sink(self):
        """返回可直接传给解析器的 `image_sink(data, suffix) -> path`。"""

        def _sink(data: bytes, suffix: str = "png") -> str:
            return self.save(data, suffix)

        return _sink

    @property
    def stats(self) -> dict[str, int]:
        return {"saved": self.saved, "reused": self.reused}
