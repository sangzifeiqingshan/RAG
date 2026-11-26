"""Document IR 数据结构（v1.0.0）。

原则：
1. 一切可追溯到原文（block_id / page_no / bbox / source_location）。
2. 允许缺失、禁止伪造（page_no 缺失时必须给 page_reason）。
3. 原始与生成分离（text 是原文；ocr_text / vision_description 是派生字段）。
4. 结构优先于文本（表格保留行列与合并关系，图片只存路径与 hash）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

IR_VERSION = "1.0.0"
SUPPORTED_IR_VERSIONS: frozenset[str] = frozenset({IR_VERSION})

BlockType = Literal[
    "title",
    "paragraph",
    "table",
    "table_caption",
    "image",
    "figure",
    "header",
    "footer",
    "list",
    "formula",
    "unknown",
]

ExtractionStatus = Literal["ok", "partial", "not_available", "not_supported", "failed"]

# block_id 里的类型缩写：短但唯一，便于人读（h=heading, t=table, i=image…）
BLOCK_TYPE_INITIAL: dict[str, str] = {
    "title": "h",
    "paragraph": "p",
    "table": "t",
    "table_caption": "tc",
    "image": "i",
    "figure": "fg",
    "header": "hd",
    "footer": "ft",
    "list": "ls",
    "formula": "fm",
    "unknown": "u",
}

# 无真实分页时 page_token 用 px，避免伪造 page_no=1
UNKNOWN_PAGE_TOKEN = "px"


def make_block_id(document_id: str, page_no: int | None, block_type: str, seq: int) -> str:
    """生成位置型 block_id：`{doc_id}:p{page}:{type}{seq}`。

    - 用页码 + 类型 + 页内序号，而不是内容 hash：内容小改不会让整篇 ID 漂移。
    - page_no 缺失时用 `px`，与真实第 1 页区分开。
    """
    token = UNKNOWN_PAGE_TOKEN if page_no is None else f"p{page_no}"
    initial = BLOCK_TYPE_INITIAL.get(block_type, "u")
    return f"{document_id}:{token}:{initial}{seq}"


@dataclass(slots=True)
class BBox:
    """标准化页面坐标：原点左上、单位 pt、已处理旋转。"""

    x0: float
    y0: float
    x1: float
    y1: float
    page_width: float | None = None
    page_height: float | None = None

    def is_valid(self, tolerance: float = 0.01) -> bool:
        """坐标必须正向；若给了页面尺寸，则需落在页面内（默认 1% 容差）。"""
        if not (self.x0 < self.x1 and self.y0 < self.y1):
            return False
        if self.page_width is not None:
            limit = self.page_width * (1 + tolerance)
            if self.x0 < 0 or self.x1 > limit:
                return False
        if self.page_height is not None:
            limit = self.page_height * (1 + tolerance)
            if self.y0 < 0 or self.y1 > limit:
                return False
        return True


@dataclass(slots=True)
class TableCell:
    row: int
    col: int
    text: str = ""
    row_span: int = 1
    col_span: int = 1
    is_header: bool = False

    def covers(self) -> set[tuple[int, int]]:
        """该单元格覆盖的 (row, col) 集合，用于校验 rows×cols 是否被完整覆盖。"""
        return {
            (self.row + dr, self.col + dc)
            for dr in range(max(self.row_span, 1))
            for dc in range(max(self.col_span, 1))
        }


@dataclass(slots=True)
class TableBlock:
    """表格结构，挂在 DocumentBlock.metadata["table"] 里。"""

    table_id: str
    page_no: int | None = None
    caption: str = ""
    headers: list[list[str]] = field(default_factory=list)
    rows: list[list[str]] = field(default_factory=list)
    cells: list[TableCell] = field(default_factory=list)
    merged_cells: list[dict[str, Any]] = field(default_factory=list)
    continuation_id: str | None = None
    bbox: BBox | None = None
    structure_confidence: float | None = None

    def expected_cell_count(self) -> int:
        return sum(len(row) for row in self.rows)


@dataclass(slots=True)
class ImageBlock:
    """图片元数据，挂在 DocumentBlock.metadata["image"] 里。"""

    image_id: str
    image_path: str = ""
    image_hash: str = ""
    page_no: int | None = None
    bbox: BBox | None = None
    caption: str = ""
    ocr_text: str = ""
    ocr_confidence: float | None = None
    vision_description: str = ""
    vision_model: str = ""
    related_section: list[str] = field(default_factory=list)
    is_decorative: bool = False
    extraction_status: ExtractionStatus = "ok"


@dataclass(slots=True)
class DocumentBlock:
    block_id: str
    document_id: str
    page_no: int | None = None
    block_type: BlockType = "paragraph"
    text: str = ""
    bbox: BBox | None = None
    section_path: list[str] = field(default_factory=list)
    reading_order: int = 0
    parent_block_id: str | None = None
    source_location: dict[str, Any] = field(default_factory=dict)
    extraction_status: ExtractionStatus = "ok"
    confidence: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def table(self) -> TableBlock | None:
        value = self.metadata.get("table")
        return value if isinstance(value, TableBlock) else None

    @property
    def image(self) -> ImageBlock | None:
        value = self.metadata.get("image")
        return value if isinstance(value, ImageBlock) else None


@dataclass(slots=True)
class DocumentIR:
    document_id: str
    filename: str
    file_type: str
    page_count: int
    parser_name: str
    parser_version: str
    ir_version: str = IR_VERSION
    content_hash: str = ""
    blocks: list[DocumentBlock] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)

    def blocks_of(self, block_type: BlockType) -> list[DocumentBlock]:
        return [block for block in self.blocks if block.block_type == block_type]

    @property
    def text_length(self) -> int:
        return sum(len(block.text) for block in self.blocks)
