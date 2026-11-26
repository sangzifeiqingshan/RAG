"""Document IR：解析器与下游之间唯一的中间表示。

设计见 `docs/architecture/document_ir_schema.md`。
"""

from app.services.ingest.ir.compat import from_parse_result
from app.services.ingest.ir.schema import (
    IR_VERSION,
    BBox,
    BlockType,
    DocumentBlock,
    DocumentIR,
    ExtractionStatus,
    ImageBlock,
    TableBlock,
    TableCell,
    make_block_id,
)
from app.services.ingest.ir.serializer import from_dict, from_json, to_dict, to_json
from app.services.ingest.ir.validator import (
    IRValidationError,
    ValidationResult,
    assert_valid,
    validate,
)

__all__ = [
    "IR_VERSION",
    "BBox",
    "BlockType",
    "DocumentBlock",
    "DocumentIR",
    "ExtractionStatus",
    "IRValidationError",
    "ImageBlock",
    "TableBlock",
    "TableCell",
    "ValidationResult",
    "assert_valid",
    "from_dict",
    "from_json",
    "from_parse_result",
    "make_block_id",
    "to_dict",
    "to_json",
    "validate",
]
