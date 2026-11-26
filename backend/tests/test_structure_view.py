"""B10 测试：结构预览视图模型 + 批量评测 CLI。"""

from __future__ import annotations

import json

from app.services.ingest.ir import (
    BBox,
    DocumentBlock,
    DocumentIR,
    ImageBlock,
    TableBlock,
    TableCell,
)
from app.services.ingest.structure_view import build_structure_view, iter_blocks

from scripts.eval_parsing import main, run


def block(block_type: str, text: str, *, order: int, page: int = 1, section=None) -> DocumentBlock:
    return DocumentBlock(
        block_id=f"d:p{page}:{block_type}{order}",
        document_id="d",
        page_no=page,
        block_type=block_type,
        text=text,
        reading_order=order,
        section_path=section or [],
        bbox=BBox(10, 10 + order, 200, 30 + order, 595, 842),
    )


def build_ir() -> DocumentIR:
    return DocumentIR(
        document_id="d",
        filename="a.pdf",
        file_type="pdf",
        page_count=1,
        parser_name="pdf_layout",
        parser_version="2.0.0",
        blocks=[
            block("title", "差旅管理制度", order=1),
            block("paragraph", "这是正文。" * 30, order=2, section=["差旅管理制度"]),
            block("table", "职级 | 标准", order=3, section=["差旅管理制度"]),
            block("image", "", order=4, section=["差旅管理制度"]),
        ],
    )


def test_view_groups_blocks_by_section_and_counts() -> None:
    ir = build_ir()
    ir.blocks[2].metadata["table"] = TableBlock(
        table_id="t1",
        page_no=1,
        caption="住宿标准",
        headers=[["职级", "标准"]],
        rows=[["员工", "300元"]],
        cells=[TableCell(0, 0, "员工"), TableCell(0, 1, "300元")],
    )
    ir.blocks[3].metadata["image"] = ImageBlock(
        image_id="img1", image_path="a.png", image_hash="h", vision_description="流程图"
    )

    view = build_structure_view(ir, max_preview=20)

    assert view["counts"]["blocks"] == 4
    assert view["counts"]["tables"] == 1
    assert view["counts"]["images"] == 1
    assert view["counts"]["sections"] == 1

    section = view["sections"][0]
    assert section["title"] == "差旅管理制度"
    assert section["path"] == ["差旅管理制度"]
    assert len(section["blocks"]) == 4  # 标题块也在本章内

    paragraph = next(item for item in section["blocks"] if item["type"] == "paragraph")
    assert len(paragraph["text_preview"]) == 20  # 预览截断
    assert paragraph["bbox"] == [10, 12, 200, 32]


def test_view_exposes_table_and_image_details() -> None:
    ir = build_ir()
    ir.blocks[2].metadata["table"] = TableBlock(
        table_id="t1",
        page_no=1,
        caption="住宿标准",
        headers=[["职级", "标准"]],
        rows=[["员工", "300元"]],
        cells=[TableCell(0, 0, "员工"), TableCell(0, 1, "300元")],
    )
    ir.blocks[3].metadata["image"] = ImageBlock(
        image_id="img1",
        image_path="a.png",
        image_hash="h",
        vision_description="流程图",
        ocr_text="申请",
    )

    blocks = iter_blocks(build_structure_view(ir))
    table_view = next(item for item in blocks if item["type"] == "table")
    image_view = next(item for item in blocks if item["type"] == "image")

    assert table_view["table"]["row_count"] == 1
    assert "表头：" in table_view["table"]["retrieval_text"]
    assert image_view["image"]["vision_description"] == "流程图"
    assert image_view["image"]["ocr_text"] == "申请"


def test_blocks_before_first_title_go_to_preamble() -> None:
    ir = DocumentIR(
        document_id="d",
        filename="a.pdf",
        file_type="pdf",
        page_count=1,
        parser_name="pdf_layout",
        parser_version="2.0.0",
        blocks=[
            block("paragraph", "开头的说明", order=1),
            block("title", "第一章", order=2),
            block("paragraph", "第一章正文", order=3),
        ],
    )

    view = build_structure_view(ir)
    assert view["sections"][0]["title"] == ""
    assert view["sections"][0]["blocks"][0]["text_preview"] == "开头的说明"
    assert view["sections"][1]["title"] == "第一章"
    assert view["counts"]["sections"] == 1


# ---------- 评测 CLI ----------


def build_docx(path) -> None:
    from docx import Document

    doc = Document()
    doc.add_heading("差旅管理制度", level=1)
    doc.add_paragraph("本制度适用于全体员工。")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "职级"
    table.cell(0, 1).text = "标准"
    table.cell(1, 0).text = "员工"
    table.cell(1, 1).text = "300元"
    doc.save(str(path))


def gold_from_ir(ir, doc_id: str) -> dict:
    text = "\n".join(block.text for block in ir.blocks if block.text)
    blocks = []
    for item in ir.blocks:
        entry = {"type": item.block_type, "text": item.text}
        if item.bbox is not None:
            entry["bbox"] = [item.bbox.x0, item.bbox.y0, item.bbox.x1, item.bbox.y1]
        blocks.append(entry)
    tables = []
    for item in ir.blocks:
        if item.table is None:
            continue
        tables.append({"rows": [*item.table.headers, *item.table.rows]})
    return {"doc_id": doc_id, "text": text, "blocks": blocks, "tables": tables}


def test_eval_cli_produces_zero_error_on_self_gold(tmp_path) -> None:
    from app.services.ingest.parser_registry import parse_to_ir

    from scripts.eval_parsing import run

    samples = tmp_path / "samples"
    gold_dir = tmp_path / "gold"
    samples.mkdir()
    gold_dir.mkdir()

    docx = samples / "case01.docx"
    build_docx(docx)

    ir = parse_to_ir(docx, "case01")
    (gold_dir / "case01.json").write_text(
        json.dumps(gold_from_ir(ir, "case01"), ensure_ascii=False), encoding="utf-8"
    )

    report = run(samples, gold_dir)

    assert report["samples"] == 1
    assert report["skipped"] == 0
    assert report["summary"]["cer"] == 0.0
    assert report["summary"]["block_type_accuracy"] == 1.0
    assert report["summary"]["table_structure"] == 1.0
    assert report["details"][0]["sample"].endswith("case01.docx")


def test_eval_cli_skips_missing_sample(tmp_path) -> None:
    samples = tmp_path / "samples"
    gold_dir = tmp_path / "gold"
    samples.mkdir()
    gold_dir.mkdir()
    (gold_dir / "ghost.json").write_text(json.dumps({"doc_id": "ghost"}), encoding="utf-8")

    report = run(samples, gold_dir)

    assert report["samples"] == 0
    assert report["skipped"] == 1
    assert "找不到对应样本" in report["skipped_items"][0]["reason"]


def test_eval_cli_writes_report_and_returns_zero(tmp_path) -> None:
    samples = tmp_path / "samples"
    gold_dir = tmp_path / "gold"
    samples.mkdir()
    gold_dir.mkdir()
    out = tmp_path / "out" / "report.json"

    code = main(
        ["--samples", str(samples), "--gold", str(gold_dir), "--out", str(out), "--strict"]
    )
    report = json.loads(out.read_text(encoding="utf-8"))

    assert code == 0  # 没有 gold 文件，也没有跳过项
    assert report["samples"] == 0
    assert report["summary"]["cer"] is None
