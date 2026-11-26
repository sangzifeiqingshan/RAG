"""IR 校验器：把"结构不合法"挡在写库之前。

规则编号与 `docs/architecture/document_ir_schema.md` 第五节一一对应：
  R1 标识非空且唯一          R6 page_no 缺失必须说明原因
  R2 块类型合法              R7 页内阅读序不重复
  R3 表格结构自洽            R8 章节路径不含空段/连续重复
  R4 图片必须有可用路径      R9 派生文本不得混入原文
  R5 bbox 合法               R10 ir_version 受支持

校验失败不整篇拒绝：调用方可以按 errors 决定"整篇失败"还是"逐块降级"。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from app.services.ingest.ir.schema import (
    BLOCK_TYPE_INITIAL,
    SUPPORTED_IR_VERSIONS,
    DocumentIR,
)

DERIVED_TEXT_SENTINEL = "【图片描述】"


@dataclass(slots=True)
class ValidationResult:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


class IRValidationError(ValueError):
    """IR 校验未通过。"""

    def __init__(self, result: ValidationResult) -> None:
        self.result = result
        detail = "；".join(result.errors[:5])
        super().__init__(f"IR 校验失败：{detail}")


def _check_table(block, result: ValidationResult) -> None:
    table = block.table
    if table is None:
        result.errors.append(f"[R3] {block.block_id} 类型为 table 但缺少 metadata.table")
        return
    if not table.table_id:
        result.errors.append(f"[R3] {block.block_id} 的 table_id 为空")
    if table.page_no is None and not block.source_location.get("page_reason"):
        result.errors.append(f"[R6] {block.block_id} 的表格缺少 page_no 且未说明原因")

    if not table.rows:
        result.warnings.append(f"[R3] {block.block_id} 表格无数据行")
        return

    if not table.cells:
        result.errors.append(f"[R3] {block.block_id} 有 rows 但 cells 为空（结构丢失）")
        return

    covered: set[tuple[int, int]] = set()
    for cell in table.cells:
        if cell.row < 0 or cell.col < 0:
            result.errors.append(f"[R3] {block.block_id} 单元格坐标非法 ({cell.row},{cell.col})")
        if cell.row_span < 1 or cell.col_span < 1:
            result.errors.append(f"[R3] {block.block_id} 单元格 span 非法")
        covered |= cell.covers()

    for row_index, row in enumerate(table.rows):
        for col_index in range(len(row)):
            if (row_index, col_index) not in covered:
                result.errors.append(
                    f"[R3] {block.block_id} 单元格 ({row_index},{col_index}) 未被 cells 覆盖"
                )

    if table.structure_confidence is not None and table.structure_confidence < 0.6:
        result.warnings.append(
            f"[R3] {block.block_id} 表格结构置信度偏低（{table.structure_confidence:.2f}）"
        )


def _check_image(block, result: ValidationResult, verify_image_files: bool) -> None:
    image = block.image
    if image is None:
        result.errors.append(f"[R4] {block.block_id} 类型为 {block.block_type} 但缺少 metadata.image")
        return
    if not image.image_id:
        result.errors.append(f"[R4] {block.block_id} 的 image_id 为空")
    if not image.image_hash:
        result.warnings.append(f"[R4] {block.block_id} 缺少 image_hash，无法去重")

    if not image.image_path:
        message = f"[R4] {block.block_id} 图片未落盘（image_path 为空）"
        if image.extraction_status == "ok":
            result.errors.append(message)
        else:
            result.warnings.append(message + "，状态为 " + image.extraction_status)
    elif verify_image_files and not Path(image.image_path).is_file():
        result.errors.append(f"[R4] {block.block_id} 图片文件不存在：{image.image_path}")

    if image.ocr_confidence is not None and image.ocr_confidence < 0.6:
        result.warnings.append(
            f"[R4] {block.block_id} OCR 置信度偏低（{image.ocr_confidence:.2f}）"
        )


def validate(ir: DocumentIR, *, verify_image_files: bool = False) -> ValidationResult:
    """校验整份 IR，返回错误与警告；不抛异常，由调用方决定处置。"""
    result = ValidationResult()

    # R10 IR 版本
    if ir.ir_version not in SUPPORTED_IR_VERSIONS:
        result.errors.append(f"[R10] 不支持的 ir_version：{ir.ir_version}")

    # R1 文档级标识
    if not ir.document_id:
        result.errors.append("[R1] document_id 为空")
    if ir.page_count < 1:
        result.warnings.append("[R1] page_count 小于 1")
    if not ir.blocks:
        result.warnings.append("[R1] 文档没有任何 block（可能是扫描件或空文件）")

    seen_ids: set[str] = set()
    orders_by_page: dict[int, set[int]] = {}

    for block in ir.blocks:
        # R1 块标识
        if not block.block_id:
            result.errors.append("[R1] 存在空 block_id")
        elif block.block_id in seen_ids:
            result.errors.append(f"[R1] block_id 重复：{block.block_id}")
        else:
            seen_ids.add(block.block_id)

        if block.document_id != ir.document_id:
            result.errors.append(
                f"[R1] {block.block_id} 的 document_id 与文档不一致：{block.document_id}"
            )

        # R2 块类型
        if block.block_type not in BLOCK_TYPE_INITIAL:
            result.errors.append(f"[R2] {block.block_id} 的 block_type 非法：{block.block_type}")

        # R5 bbox
        if block.bbox is not None and not block.bbox.is_valid():
            result.errors.append(f"[R5] {block.block_id} 的 bbox 非法")

        # R6 页码缺失必须说明原因
        if block.page_no is None and not block.source_location.get("page_reason"):
            result.errors.append(f"[R6] {block.block_id} 缺少 page_no 且未说明原因")

        # R7 页内阅读序
        if block.page_no is not None and block.reading_order > 0:
            used = orders_by_page.setdefault(block.page_no, set())
            if block.reading_order in used:
                result.errors.append(
                    f"[R7] 第 {block.page_no} 页 reading_order={block.reading_order} 重复"
                )
            used.add(block.reading_order)

        # R8 章节路径
        for index, segment in enumerate(block.section_path):
            if not segment or not segment.strip():
                result.errors.append(f"[R8] {block.block_id} 的 section_path 存在空段")
                break
            if index and block.section_path[index - 1] == segment:
                result.errors.append(f"[R8] {block.block_id} 的 section_path 存在连续重复段")
                break

        # R9 派生文本不得混入原文
        if DERIVED_TEXT_SENTINEL in block.text:
            result.errors.append(f"[R9] {block.block_id} 的 text 混入了图片描述标记")
        if block.image and block.image.vision_description:
            if block.text.strip() == block.image.vision_description.strip():
                result.errors.append(f"[R9] {block.block_id} 的 text 疑似是视觉描述原文")

        # R3 / R4 类型专属
        if block.block_type == "table":
            _check_table(block, result)
        elif block.block_type in {"image", "figure"}:
            _check_image(block, result, verify_image_files)

    return result


def assert_valid(ir: DocumentIR, *, verify_image_files: bool = False) -> None:
    """校验失败直接抛 IRValidationError，供管线与测试使用。"""
    result = validate(ir, verify_image_files=verify_image_files)
    if not result.ok:
        raise IRValidationError(result)
