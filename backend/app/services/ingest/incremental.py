"""增量更新：按块级 content_hash 做 diff，只重写变更块。"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

from app.schemas.document import Chunk

_WHITESPACE = re.compile(r"\s+")


def content_hash(text: str) -> str:
    normalized = _WHITESPACE.sub(" ", text).strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


@dataclass(slots=True)
class IngestPlan:
    to_write: list[Chunk] = field(default_factory=list)
    to_write_hashes: list[str] = field(default_factory=list)
    to_delete_hashes: list[str] = field(default_factory=list)

    @property
    def unchanged(self) -> int:
        return 0

    @property
    def written(self) -> int:
        return len(self.to_write)

    @property
    def deleted(self) -> int:
        return len(self.to_delete_hashes)


def plan_incremental(chunks: list[Chunk], existing: dict[str, str]) -> IngestPlan:
    """对比新分块与已入库 hash 集合，产出需要写入与删除的部分。

    existing: {content_hash: chunk_id}
    """
    new_hashes = {content_hash(chunk.text) for chunk in chunks}

    plan = IngestPlan()
    for chunk in chunks:
        digest = content_hash(chunk.text)
        if digest in existing:
            continue
        plan.to_write.append(chunk)
        plan.to_write_hashes.append(digest)

    plan.to_delete_hashes = [digest for digest in existing if digest not in new_hashes]
    return plan


def hashes_for(chunks: list[Chunk]) -> list[str]:
    return [content_hash(chunk.text) for chunk in chunks]
