"""单文档评测：IR vs 人工标注（gold），各项指标分开输出。

gold JSON 结构（见 `data/eval/document_parsing_v2/gold_template.json`）：

    {
      "doc_id": "sample_01",
      "text": "全文纯文本（用于 CER）",
      "blocks": [{"type": "title", "text": "...", "bbox": [x0,y0,x1,y1]}],
      "tables": [{"rows": [["列1","列2"], ["值1","值2"]]}]
    }

原则：指标分开报，不给综合分；缺失的标注项记 `None` 而不是 0。
"""

from __future__ import annotations

from typing import Any

from app.services.ingest.evaluation.layout_metrics import match_boxes
from app.services.ingest.evaluation.table_metrics import (
    cell_content_accuracy,
    cross_page_continuity,
    structure_similarity,
)
from app.services.ingest.evaluation.text_metrics import (
    block_type_accuracy,
    cer,
    duplicate_rate,
    heading_level_accuracy,
    reading_order_accuracy,
    text_completeness,
    wer,
)
from app.services.ingest.ir.schema import DocumentIR

TEXT_TYPES = {"title", "paragraph", "list", "table", "table_caption", "formula", "unknown"}


def _block_bbox(block) -> tuple[float, float, float, float] | None:
    box = block.bbox
    if box is None:
        return None
    return (box.x0, box.y0, box.x1, box.y1)


def evaluate_document(ir: DocumentIR, gold: dict) -> dict:
    """返回各项指标；标注里没有的项返回 None（表示"未测"）。"""
    metrics: dict[str, Any | None] = {
        "cer": None,
        "wer": None,
        "text_completeness": None,
        "duplicate_rate": None,
        "block_type_accuracy": None,
        "reading_order_accuracy": None,
        "heading_level_accuracy": None,
        "bbox_iou": None,
        "bbox_matched": None,
        "table_structure": None,
        "table_cell_accuracy": None,
        "table_detection_precision": None,
        "table_detection_recall": None,
        "cross_page_continuity": None,
    }

    pred_text = "\n".join(block.text for block in ir.blocks if block.text)
    gold_text = gold.get("text")
    if gold_text:
        metrics["cer"] = round(cer(pred_text, gold_text), 4)
        metrics["wer"] = round(wer(pred_text, gold_text), 4)
        metrics["text_completeness"] = round(
            text_completeness(gold_text.splitlines(), pred_text), 4
        )
        metrics["duplicate_rate"] = round(duplicate_rate(pred_text), 4)

    gold_blocks = gold.get("blocks") or []
    if gold_blocks:
        gold_types = [item.get("type", "unknown") for item in gold_blocks]
        pred_types = [block.block_type for block in ir.blocks]
        metrics["block_type_accuracy"] = round(block_type_accuracy(pred_types, gold_types), 4)
        pred_titles = [
            (block.text, block.source_location.get("level"))
            for block in ir.blocks
            if block.block_type == "title"
        ]
        gold_titles = [
            (item.get("text", ""), item.get("level"))
            for item in gold_blocks
            if item.get("type") == "title" and item.get("level") is not None
        ]
        if gold_titles:
            metrics["heading_level_accuracy"] = round(
                heading_level_accuracy(pred_titles, gold_titles), 4
            )
        metrics["reading_order_accuracy"] = round(
            reading_order_accuracy([item.get("text", "") for item in gold_blocks], [b.text for b in ir.blocks]),
            4,
        )

        pred_boxes = [
            (block.block_type, box)
            for block in ir.blocks
            if block.block_type in TEXT_TYPES and (box := _block_bbox(block))
        ]
        gold_boxes = [
            (item.get("type", "unknown"), tuple(item["bbox"]))
            for item in gold_blocks
            if item.get("bbox")
        ]
        if pred_boxes and gold_boxes:
            result = match_boxes(pred_boxes, gold_boxes)
            metrics["bbox_iou"] = round(result.mean_iou, 4)
            metrics["bbox_matched"] = result.matched

    gold_tables = gold.get("tables") or []
    pred_tables = [block.table for block in ir.blocks if block.table is not None]
    if gold_tables:
        metrics["table_detection_recall"] = round(min(len(pred_tables), len(gold_tables)) / len(gold_tables), 4)
        if pred_tables:
            metrics["table_detection_precision"] = round(
                min(len(pred_tables), len(gold_tables)) / len(pred_tables), 4
            )
            structure_scores: list[float] = []
            cell_scores: list[float] = []
            for pred_table, gold_table in zip(pred_tables, gold_tables, strict=False):
                gold_rows = gold_table.get("rows") or []
                pred_rows = [list(pred_table.headers[0]), *pred_table.rows] if pred_table.headers else list(pred_table.rows)
                structure_scores.append(structure_similarity(pred_rows, gold_rows))
                cell_scores.append(cell_content_accuracy(pred_rows, gold_rows))
            metrics["table_structure"] = round(sum(structure_scores) / len(structure_scores), 4)
            metrics["table_cell_accuracy"] = round(sum(cell_scores) / len(cell_scores), 4)

            cross_gold = [item for item in gold_tables if item.get("cross_page")]
            if cross_gold:
                groups = [
                    [" ".join(str(cell) for cell in row) for row in [*table.headers, *table.rows]]
                    for table in pred_tables
                ]
                gold_rows = [
                    " ".join(str(cell) for cell in row)
                    for item in cross_gold
                    for row in item.get("rows", [])
                ]
                metrics["cross_page_continuity"] = round(
                    cross_page_continuity(groups, gold_rows), 4
                )

    metrics["doc_id"] = ir.document_id  # type: ignore[assignment]
    metrics["parser"] = f"{ir.parser_name}@{ir.parser_version}"  # type: ignore[assignment]
    return metrics


def evaluate_samples(samples: list[tuple[DocumentIR, dict]]) -> dict:
    """批量评测：逐项求均值，未测项（None）不计入分母。"""
    rows = [evaluate_document(ir, gold) for ir, gold in samples]
    keys = [
        "cer",
        "wer",
        "block_type_accuracy",
        "reading_order_accuracy",
        "bbox_iou",
        "table_structure",
        "table_cell_accuracy",
        "table_detection_precision",
        "table_detection_recall",
    ]
    summary: dict[str, Any | None] = {}
    for key in keys + ['text_completeness', 'duplicate_rate', 'heading_level_accuracy', 'cross_page_continuity']:
        values = [row[key] for row in rows if isinstance(row.get(key), (int, float))]
        summary[key] = round(sum(values) / len(values), 4) if values else None
    summary["samples"] = len(rows)  # type: ignore[assignment]
    return {"summary": summary, "details": rows}
