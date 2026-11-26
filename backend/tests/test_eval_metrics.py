"""B9 测试：文本/布局/表格指标 + 单文档评测 + 反馈标签。"""

from __future__ import annotations

import pytest
from app.services.ingest.evaluation import (
    block_type_accuracy,
    build_feedback,
    cell_content_accuracy,
    cer,
    evaluate_document,
    evaluate_samples,
    iou,
    levenshtein,
    match_boxes,
    normalize_label,
    reading_order_accuracy,
    structure_similarity,
    summarize,
    wer,
)
from app.services.ingest.ir import BBox, DocumentBlock, DocumentIR, TableBlock, TableCell


def block(text: str, block_type: str = "paragraph", order: int = 1, bbox=None) -> DocumentBlock:
    return DocumentBlock(
        block_id=f"d:p1:{block_type}{order}",
        document_id="d",
        page_no=1,
        block_type=block_type,
        text=text,
        reading_order=order,
        bbox=bbox,
    )


def make_ir(blocks) -> DocumentIR:
    return DocumentIR(
        document_id="d",
        filename="a.pdf",
        file_type="pdf",
        page_count=1,
        parser_name="pdf_layout",
        parser_version="2.0.0",
        blocks=blocks,
    )


# ---------- 文本指标 ----------


def test_levenshtein_and_cer() -> None:
    assert levenshtein("abc", "abc") == 0
    assert levenshtein("abc", "abd") == 1
    assert levenshtein("", "abc") == 3
    assert cer("差旅制度", "差旅制度") == 0.0
    assert cer("差旅制度", "差旅管理办法") == pytest.approx(4 / 6, abs=1e-6)


def test_cer_handles_empty_gold() -> None:
    assert cer("", "") == 0.0
    assert cer("有内容", "") == 1.0


def test_wer_counts_word_edits() -> None:
    assert wer("a b c", "a b c") == 0.0
    assert wer("a b", "a b c") == pytest.approx(1 / 3, abs=1e-6)


def test_block_type_accuracy_tolerates_missing_block() -> None:
    gold = ["title", "paragraph", "paragraph", "table"]
    pred = ["title", "paragraph", "table"]
    score = block_type_accuracy(pred, gold)
    assert 0 < score < 1


def test_block_type_accuracy_perfect() -> None:
    assert block_type_accuracy(["title", "table"], ["title", "table"]) == 1.0


def test_reading_order_accuracy_detects_swap() -> None:
    gold = ["甲", "乙", "丙"]
    assert reading_order_accuracy(gold, ["甲", "乙", "丙"]) == 1.0
    assert reading_order_accuracy(gold, ["乙", "甲", "丙"]) < 1.0


# ---------- 布局指标 ----------


def test_iou_basic() -> None:
    assert iou((0, 0, 10, 10), (0, 0, 10, 10)) == 1.0
    assert iou((0, 0, 10, 10), (20, 20, 30, 30)) == 0.0
    assert 0.3 < iou((0, 0, 10, 10), (5, 0, 15, 10)) < 0.4


def test_match_boxes_requires_same_type_and_threshold() -> None:
    pred = [("title", (0, 0, 10, 10)), ("paragraph", (0, 20, 10, 30))]
    gold = [("title", (0, 0, 10, 10)), ("paragraph", (0, 20, 10, 30))]
    result = match_boxes(pred, gold)
    assert result.matched == 2
    assert result.mean_iou == 1.0

    wrong_type = match_boxes([("table", (0, 0, 10, 10))], [("title", (0, 0, 10, 10))])
    assert wrong_type.matched == 0


# ---------- 表格指标 ----------


def test_cell_content_accuracy_and_structure() -> None:
    gold = [["职级", "标准"], ["员工", "300元"]]
    same = [["职级", "标准"], ["员工", "300元"]]
    assert cell_content_accuracy(same, gold) == 1.0
    assert structure_similarity(same, gold) == 1.0

    missing_row = [["职级", "标准"]]
    assert cell_content_accuracy(missing_row, gold) == 0.5
    score = structure_similarity(missing_row, gold)
    assert 0.3 < score < 0.9


# ---------- 单文档评测 ----------


def test_evaluate_document_reports_metrics_separately() -> None:
    table = TableBlock(
        table_id="t1",
        page_no=1,
        headers=[["职级", "标准"]],
        rows=[["员工", "300元"]],
        cells=[TableCell(0, 0, "员工"), TableCell(0, 1, "300元")],
    )
    ir = make_ir(
        [
            block("差旅制度", "title", 1, BBox(72, 110, 260, 130, 595, 842)),
            block("本制度适用于全体员工。", "paragraph", 2, BBox(72, 150, 480, 166, 595, 842)),
            block("职级 | 标准", "table", 3, BBox(72, 200, 500, 260, 595, 842)),
        ]
    )
    ir.blocks[2].metadata["table"] = table

    gold = {
        "text": "差旅制度\n本制度适用于全体员工。\n职级 | 标准",
        "blocks": [
            {"type": "title", "text": "差旅制度", "bbox": [72, 110, 260, 130]},
            {"type": "paragraph", "text": "本制度适用于全体员工。", "bbox": [72, 150, 480, 166]},
            {"type": "table", "text": "职级 | 标准", "bbox": [72, 200, 500, 260]},
        ],
        "tables": [{"rows": [["职级", "标准"], ["员工", "300元"]]}],
    }

    metrics = evaluate_document(ir, gold)

    assert metrics["cer"] == 0.0
    assert metrics["block_type_accuracy"] == 1.0
    assert metrics["reading_order_accuracy"] == 1.0
    assert metrics["bbox_iou"] == 1.0
    assert metrics["table_structure"] is not None
    assert metrics["doc_id"] == "d"


def test_evaluate_document_marks_unmeasured_as_none() -> None:
    ir = make_ir([block("内容")])
    metrics = evaluate_document(ir, {"blocks": []})

    assert metrics["cer"] is None
    assert metrics["table_structure"] is None
    assert metrics["bbox_iou"] is None


def test_evaluate_samples_averages_measured_only() -> None:
    ir = make_ir([block("甲乙丙", "title", 1)])
    gold_full = {"text": "甲乙丙", "blocks": [{"type": "title", "text": "甲乙丙"}]}
    gold_partial = {"blocks": [{"type": "title", "text": "甲乙丙"}]}

    report = evaluate_samples([(ir, gold_full), (ir, gold_partial)])

    assert report["summary"]["samples"] == 2
    assert report["summary"]["cer"] == 0.0  # 只有一条有 text，按有值的那条平均
    assert len(report["details"]) == 2


# ---------- 反馈 ----------


def test_feedback_labels_validated_and_summarized() -> None:
    assert normalize_label("WRONG_OCR") == "wrong_ocr"
    with pytest.raises(ValueError):
        normalize_label("bad_label")

    items = [
        build_feedback("d1", "b1", "correct"),
        build_feedback("d1", "b2", "wrong_ocr"),
        build_feedback("d1", "b3", "wrong_table_structure"),
    ]
    summary = summarize(items)

    assert summary["total"] == 3
    assert summary["correct_rate"] == pytest.approx(1 / 3, abs=1e-4)
    assert summary["wrong_ocr"] == pytest.approx(1 / 3, abs=1e-4)


def test_build_feedback_requires_ids() -> None:
    with pytest.raises(ValueError):
        build_feedback("", "b1", "correct")
