"""P2 测试：新增评测指标 + 12 类合成样本生成器。"""

from __future__ import annotations

import json

import pytest
from app.services.ingest.evaluation import (
    cross_page_continuity,
    duplicate_rate,
    evaluate_document,
    heading_level_accuracy,
    text_completeness,
)

from scripts.make_eval_samples import CATEGORIES, generate

# ---------- 新指标 ----------


def test_text_completeness_line_based() -> None:
    gold_lines = ["第一章 总则", "本制度适用于全体员工。", "第二章 考勤"]
    full = "\n".join(gold_lines)
    partial = "第一章 总则\n本制度适用于全体员工。"

    assert text_completeness(gold_lines, full) == 1.0
    assert text_completeness(gold_lines, partial) == pytest.approx(2 / 3, abs=1e-4)
    assert text_completeness([], "任意") == 1.0
    assert text_completeness(gold_lines, "") == 0.0


def test_duplicate_rate_detects_repeats() -> None:
    clean = "这是一段正常文本，没有重复内容。"
    assert duplicate_rate(clean) == 0.0

    repeated = "页眉水印水印页眉水印水印页眉水印水印页眉水印水印"
    assert duplicate_rate(repeated) > 0.3

    assert duplicate_rate("短") == 0.0


def test_heading_level_accuracy_matches_by_text() -> None:
    gold = [("Chapter One", 1), ("Section A", 2), ("Section B", 2)]
    pred = [("Chapter One", 1), ("Section A", 3), ("Section B", 2)]
    assert heading_level_accuracy(pred, gold) == pytest.approx(2 / 3, abs=1e-4)

    wrong_all = [("Chapter One", 2), ("Section A", 1), ("Section B", 1)]
    assert heading_level_accuracy(wrong_all, gold) == 0.0


def test_cross_page_continuity_rewards_order() -> None:
    gold = ["Level | Allowance", "Staff | 300", "Manager | 500", "VP | 800"]
    merged = [gold]  # 跨页表被合并成连续行
    assert cross_page_continuity(merged, gold) == pytest.approx(1.0, abs=1e-4)

    swapped = [gold[:1] + gold[2:] + gold[1:2]]  # 行序被打乱
    score = cross_page_continuity(swapped, gold)
    assert score < 1.0

    assert cross_page_continuity([], ["row"]) == 0.0
    assert cross_page_continuity([], []) == 1.0


# ---------- 生成器 ----------


def test_generator_produces_12_categories_with_gold(tmp_path) -> None:
    report = generate(tmp_path, None)

    assert report["categories"] == 12
    assert report["files"] == 12

    gold_files = list((tmp_path / "gold").rglob("*.json"))
    assert len(gold_files) == 12

    for path in gold_files:
        gold = json.loads(path.read_text(encoding="utf-8"))
        assert gold["synthetic"] is True, "合成样本必须带 synthetic 标记"
        assert gold["category"] in CATEGORIES
        assert isinstance(gold["text"], str) and gold["text"]
        assert isinstance(gold["blocks"], list)


def test_generator_respects_category_filter(tmp_path) -> None:
    report = generate(tmp_path, ["plain_pdf", "complex_docx"])
    assert report["files"] == 2
    assert (tmp_path / "samples" / "plain_pdf" / "plain.pdf").is_file()
    assert (tmp_path / "samples" / "complex_docx" / "handbook.docx").is_file()


def test_generator_unknown_category_rejected(tmp_path) -> None:
    import pytest

    with pytest.raises(ValueError, match="未知类别"):
        generate(tmp_path, ["not_a_category"])


# ---------- 评测器接入新指标 ----------


def test_evaluator_reports_new_metrics_when_gold_provides(tmp_path) -> None:
    from app.services.ingest.ir import BBox, DocumentBlock, DocumentIR

    def block(text: str, block_type: str, level=None) -> DocumentBlock:
        return DocumentBlock(
            block_id=f"d:p1:{block_type}{len(text)}",
            document_id="d",
            page_no=1,
            block_type=block_type,
            text=text,
            reading_order=1,
            bbox=BBox(72, 100, 300, 130, 595, 842),
            source_location={"level": level} if level else {},
        )

    ir = DocumentIR(
        document_id="d",
        filename="a.pdf",
        file_type="pdf",
        page_count=1,
        parser_name="pdf_layout",
        parser_version="2.0.0",
        blocks=[block("Chapter One", "title", 1), block("Body content here.", "paragraph")],
    )
    gold = {
        "text": "Chapter One\nBody content here.",
        "blocks": [
            {"type": "title", "text": "Chapter One", "level": 1, "bbox": [72, 100, 300, 130]},
            {"type": "paragraph", "text": "Body content here.", "bbox": [72, 140, 300, 170]},
        ],
    }

    metrics = evaluate_document(ir, gold)

    assert metrics["text_completeness"] == 1.0
    assert metrics["heading_level_accuracy"] == 1.0
    assert metrics["duplicate_rate"] is not None
    assert metrics["cross_page_continuity"] is None  # gold 没有跨页表
