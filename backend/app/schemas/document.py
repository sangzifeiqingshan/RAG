"""文档解析与分块的数据结构。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

BlockType = Literal["text", "title", "table", "image"]
ChunkType = Literal["parent", "child"]


@dataclass(slots=True)
class ParsedBlock:
    """解析器输出的最小结构单元，所有格式统一到这一层。"""

    text: str
    page_no: int = 1
    block_type: BlockType = "text"
    level: int | None = None
    image_path: str | None = None
    # 内嵌图片（PDF/PPTX/DOCX）在内存中携带原始字节，避免落临时文件；
    # 独立图片文件仍用 image_path 指向上传落盘路径。
    image_bytes: bytes | None = None
    image_suffix: str | None = None


@dataclass(slots=True)
class ParseResult:
    blocks: list[ParsedBlock] = field(default_factory=list)
    page_count: int = 1
    warnings: list[str] = field(default_factory=list)

    @property
    def char_count(self) -> int:
        return sum(len(block.text) for block in self.blocks)


@dataclass(slots=True)
class Chunk:
    """父子分块结果。child 用于建索引，parent 用于送 LLM。"""

    chunk_id: str
    doc_id: str
    chunk_type: ChunkType
    text: str
    page_no: int
    char_start: int
    char_end: int
    token_count: int
    parent_id: str | None = None
