"""生成 12 类**合成**复杂文档评测样本（含构造时即知的 gold 标注）。

⚠️ 诚实声明：这些是合成样本，gold 由"生成时的已知内容"构造。
它们能验证解析器的机械能力（版面/表格/OCR/层级），**不能代表真实生产文档效果**。
所有产物 gold 都带 `"synthetic": true`；真实企业文档样本必须人工标注且不带此标记。

用法：
    python -m scripts.make_eval_samples --out data/eval/document_parsing_v2
    python -m scripts.make_eval_samples --categories plain_pdf,scanned_pdf
"""

from __future__ import annotations

import argparse
import io
import json
import random
import sys
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

CATEGORIES = [
    "plain_pdf",
    "two_column_pdf",
    "multi_heading_pdf",
    "scanned_pdf",
    "mixed_image_pdf",
    "cross_page_table_pdf",
    "merged_table_docx",
    "complex_docx",
    "docx_table_image",
    "multi_page_pptx",
    "chart_pptx",
    "low_quality_scan",
]

PAGE_W, PAGE_H = 595.0, 842.0


# ---------- PDF 基础工具 ----------


def _png_bytes(*, size=(160, 110), noise: bool = True) -> bytes:
    from PIL import Image

    if noise:
        image = Image.new("RGB", size)
        rnd = random.Random(2026)
        image.putdata(
            [(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256)) for _ in range(size[0] * size[1])]
        )
    else:
        image = Image.new("RGB", size, (90, 120, 200))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _text_pdf(pages: list[list[dict]]) -> bytes:
    """pages: 每页一个块列表 [{text, size, y, x0}]。返回 PDF 字节（ASCII 文本）。"""
    import pymupdf

    doc = pymupdf.open()
    for page_items in pages:
        page = doc.new_page(width=PAGE_W, height=PAGE_H)
        y = 120.0
        for item in page_items:
            page.insert_text(
                pymupdf.Point(item.get("x0", 72.0), item.get("y", y)),
                item["text"],
                fontsize=item.get("size", 10),
            )
            y = item.get("y", y)
    payload = doc.tobytes()
    doc.close()
    return payload


def _save_pdf(payload: bytes, out_dir: Path, category: str, name: str) -> Path:
    target = out_dir / "samples" / category
    target.mkdir(parents=True, exist_ok=True)
    path = target / f"{name}.pdf"
    path.write_bytes(payload)
    return path


def _gold(
    category: str,
    name: str,
    *,
    text: str,
    blocks: list[dict],
    tables: list[dict] | None = None,
    titles: list[dict] | None = None,
) -> dict:
    gold = {
        "doc_id": f"{category}_{name}",
        "category": category,
        "synthetic": True,
        "text": text,
        "blocks": blocks,
    }
    if tables:
        gold["tables"] = tables
    if titles:
        gold["titles"] = titles
    return gold


def _write_gold(out_dir: Path, category: str, name: str, gold: dict) -> Path:
    target = out_dir / "gold" / category
    target.mkdir(parents=True, exist_ok=True)
    path = target / f"{name}.json"
    path.write_text(json.dumps(gold, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


# ---------- 12 类构造器 ----------


def build_plain_pdf(out_dir: Path) -> list[tuple[Path, dict]]:
    lines = ["Quarterly Review", "Revenue grew steadily this quarter.", "Costs remain under control.", "Next focus: retention."]
    payload = _text_pdf(
        [[{"text": "Quarterly Review", "size": 18, "y": 120}, *[{"text": line, "size": 10, "y": 170 + i * 20} for i, line in enumerate(lines[1:])]]]
    )
    path = _save_pdf(payload, out_dir, "plain_pdf", "plain")
    text = "\n".join(lines)

    def _bbox(value: str, size: float, y: float) -> list[float]:
        # insert_text 的 y 是基线：渲染框 y0≈y-size（上伸部），y1≈y+0.28*size（下延部），
        # 宽度按 ASCII 平均字宽 0.52*size 估算。这样 gold 才能与真实 bbox 做 IoU。
        return [
            72.0,
            round(y - size, 1),
            round(72.0 + len(value) * size * 0.52, 1),
            round(y + size * 0.28, 1),
        ]

    blocks = [
        {"type": "title", "text": lines[0], "bbox": _bbox(lines[0], 18, 120)},
        *[
            {"type": "paragraph", "text": line, "bbox": _bbox(line, 10, 170 + i * 20)}
            for i, line in enumerate(lines[1:])
        ],
    ]
    gold = _gold("plain_pdf", "plain", text=text, blocks=blocks)
    _write_gold(out_dir, "plain_pdf", "plain", gold)
    return [(path, gold)]


def build_two_column_pdf(out_dir: Path) -> list[tuple[Path, dict]]:
    import pymupdf

    left = [f"Left column line {i}" for i in range(5)]
    right = [f"Right column line {i}" for i in range(5)]
    doc = pymupdf.open()
    page = doc.new_page(width=PAGE_W, height=PAGE_H)
    for i, line in enumerate(left):
        page.insert_text(pymupdf.Point(72, 140 + i * 20), line, fontsize=10)
    for i, line in enumerate(right):
        page.insert_text(pymupdf.Point(330, 140 + i * 20), line, fontsize=10)
    payload = doc.tobytes()
    doc.close()
    path = _save_pdf(payload, out_dir, "two_column_pdf", "two_col")

    ordered = left + right
    gold = _gold(
        "two_column_pdf",
        "two_col",
        text="\n".join(ordered),
        blocks=[{"type": "paragraph", "text": line} for line in ordered],
    )
    _write_gold(out_dir, "two_column_pdf", "two_col", gold)
    return [(path, gold)]


def build_multi_heading_pdf(out_dir: Path) -> list[tuple[Path, dict]]:
    items = [
        {"text": "Chapter One Overview", "size": 16, "type": "title", "level": 1},
        {"text": "Section One Scope", "size": 13, "type": "title", "level": 2},
        {"text": "Body text under section one.", "size": 10, "type": "paragraph"},
        {"text": "Section Two Data", "size": 13, "type": "title", "level": 2},
        {"text": "Body text under section two.", "size": 10, "type": "paragraph"},
    ]
    pages = [[{"text": item["text"], "size": item["size"], "y": 120 + i * 30} for i, item in enumerate(items)]]
    payload = _text_pdf(pages)
    path = _save_pdf(payload, out_dir, "multi_heading_pdf", "levels")

    text = "\n".join(item["text"] for item in items)
    blocks = [
        {"type": item["type"], "text": item["text"], **({"level": item["level"]} if "level" in item else {})}
        for item in items
    ]
    gold = _gold(
        "multi_heading_pdf",
        "levels",
        text=text,
        blocks=blocks,
        titles=[{"text": item["text"], "level": item["level"]} for item in items if item["type"] == "title"],
    )
    _write_gold(out_dir, "multi_heading_pdf", "levels", gold)
    return [(path, gold)]


def build_scanned_pdf(out_dir: Path) -> list[tuple[Path, dict]]:
    """扫描件：文字先渲染成图片，再以纯图片页进入 PDF（解析必须走 OCR）。"""
    import pymupdf
    from PIL import Image, ImageDraw

    lines = ["SCAN PAGE ONE", "Invoice total is 1250 CNY.", "Payment due in 30 days."]
    image = Image.new("RGB", (620, 300), (250, 250, 250))
    draw = ImageDraw.Draw(image)
    for i, line in enumerate(lines):
        draw.text((30, 30 + i * 34), line, fill=(30, 30, 30))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")

    doc = pymupdf.open()
    page = doc.new_page(width=PAGE_W, height=PAGE_H)
    page.insert_image(pymupdf.Rect(40, 80, 555, 400), stream=buffer.getvalue())
    payload = doc.tobytes()
    doc.close()
    path = _save_pdf(payload, out_dir, "scanned_pdf", "scan1")

    text = "\n".join(lines)
    gold = _gold(
        "scanned_pdf",
        "scan1",
        text=text,
        blocks=[{"type": "paragraph", "text": line} for line in lines],
    )
    gold["requires_ocr"] = True
    _write_gold(out_dir, "scanned_pdf", "scan1", gold)
    return [(path, gold)]


def build_mixed_image_pdf(out_dir: Path) -> list[tuple[Path, dict]]:
    import pymupdf

    png = _png_bytes(noise=True)
    doc = pymupdf.open()
    page = doc.new_page(width=PAGE_W, height=PAGE_H)
    page.insert_text(pymupdf.Point(72, 120), "Mixing Text And Figures", fontsize=16)
    page.insert_text(pymupdf.Point(72, 160), "The chart below shows quarterly cost.", fontsize=10)
    page.insert_image(pymupdf.Rect(80, 190, 300, 330), stream=png)
    payload = doc.tobytes()
    doc.close()
    path = _save_pdf(payload, out_dir, "mixed_image_pdf", "mixed")

    text = "Mixing Text And Figures\nThe chart below shows quarterly cost."
    gold = _gold(
        "mixed_image_pdf",
        "mixed",
        text=text,
        blocks=[
            {"type": "title", "text": "Mixing Text And Figures"},
            {"type": "paragraph", "text": "The chart below shows quarterly cost."},
            {"type": "image", "text": ""},
        ],
    )
    _write_gold(out_dir, "mixed_image_pdf", "mixed", gold)
    return [(path, gold)]


def build_cross_page_table_pdf(out_dir: Path) -> list[tuple[Path, dict]]:
    import pymupdf

    rows = [
        ["Level", "Allowance", "Approval"],
        ["Staff", "300 CNY", "Dept"],
        ["Manager", "500 CNY", "Director"],
        ["VP", "800 CNY", "CEO"],
        ["Board", "1200 CNY", "Board"],
    ]
    doc = pymupdf.open()
    edges_x = [72.0, 210.0, 340.0, 500.0]
    for page_index, chunk in enumerate((rows[:3], rows[3:])):
        page = doc.new_page(width=PAGE_W, height=PAGE_H)
        top = 150.0
        row_h = 30.0
        bottom = top + row_h * len(chunk)
        for x in edges_x:
            page.draw_line(pymupdf.Point(x, top), pymupdf.Point(x, bottom))
        for r in range(len(chunk) + 1):
            page.draw_line(pymupdf.Point(edges_x[0], top + r * row_h), pymupdf.Point(edges_x[-1], top + r * row_h))
        for r, row in enumerate(chunk):
            for c, value in enumerate(row):
                page.insert_text(pymupdf.Point(edges_x[c] + 4, top + r * row_h + 20), value, fontsize=10)
        if page_index == 1:
            page.insert_text(pymupdf.Point(72, 120), "Table continued", fontsize=9)
    payload = doc.tobytes()
    doc.close()
    path = _save_pdf(payload, out_dir, "cross_page_table_pdf", "cross")

    gold = _gold(
        "cross_page_table_pdf",
        "cross",
        text="\n".join(" | ".join(row) for row in rows),
        blocks=[],
        tables=[{"rows": rows, "cross_page": True}],
    )
    _write_gold(out_dir, "cross_page_table_pdf", "cross", gold)
    return [(path, gold)]


def build_merged_table_docx(out_dir: Path) -> list[tuple[Path, dict]]:
    from docx import Document

    doc = Document()
    doc.add_heading("Merged Cell Report", level=1)
    table = doc.add_table(rows=3, cols=3)
    data = [["Region", "Q1", "Q2"], ["East", "100", "120"], ["West", "90", "110"]]
    for r, row in enumerate(data):
        for c, value in enumerate(row):
            table.cell(r, c).text = value
    table.cell(0, 0).merge(table.cell(0, 1))
    doc.save(buffer := io.BytesIO())
    path = out_dir / "samples" / "merged_table_docx"
    path.mkdir(parents=True, exist_ok=True)
    file_path = path / "merged.docx"
    file_path.write_bytes(buffer.getvalue())

    gold = _gold(
        "merged_table_docx",
        "merged",
        text="Merged Cell Report\nRegion | Q1 | Q2\nEast | 100 | 120\nWest | 90 | 110",
        blocks=[{"type": "title", "text": "Merged Cell Report", "level": 1}],
        tables=[{"rows": [["Region", "Q1"], ["East", "100", "120"], ["West", "90", "110"]], "merged": True}],
    )
    _write_gold(out_dir, "merged_table_docx", "merged", gold)
    return [(file_path, gold)]


def build_complex_docx(out_dir: Path) -> list[tuple[Path, dict]]:
    from docx import Document

    doc = Document()
    doc.add_heading("Employee Handbook", level=1)
    doc.add_heading("Chapter One General", level=2)
    doc.add_paragraph("This handbook applies to everyone.")
    doc.add_paragraph("1. Follow the rules.", style="List Bullet")
    doc.add_heading("Chapter Two Conduct", level=2)
    doc.add_paragraph("Be professional at work.")
    doc.save(buffer := io.BytesIO())
    path = out_dir / "samples" / "complex_docx"
    path.mkdir(parents=True, exist_ok=True)
    file_path = path / "handbook.docx"
    file_path.write_bytes(buffer.getvalue())

    text = "Employee Handbook\nChapter One General\nThis handbook applies to everyone.\n1. Follow the rules.\nChapter Two Conduct\nBe professional at work."
    gold = _gold(
        "complex_docx",
        "handbook",
        text=text,
        blocks=[
            {"type": "title", "text": "Employee Handbook", "level": 1},
            {"type": "title", "text": "Chapter One General", "level": 2},
            {"type": "paragraph", "text": "This handbook applies to everyone."},
            {"type": "list", "text": "1. Follow the rules."},
            {"type": "title", "text": "Chapter Two Conduct", "level": 2},
            {"type": "paragraph", "text": "Be professional at work."},
        ],
        titles=[
            {"text": "Employee Handbook", "level": 1},
            {"text": "Chapter One General", "level": 2},
            {"text": "Chapter Two Conduct", "level": 2},
        ],
    )
    _write_gold(out_dir, "complex_docx", "handbook", gold)
    return [(file_path, gold)]


def build_docx_table_image(out_dir: Path) -> list[tuple[Path, dict]]:
    import pymupdf  # noqa: F401 - 保持依赖一致
    from docx import Document

    doc = Document()
    doc.add_heading("Budget Sheet", level=1)
    doc.add_paragraph("Budget overview by department.")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Dept"
    table.cell(0, 1).text = "Budget"
    table.cell(1, 0).text = "R&D"
    table.cell(1, 1).text = "2000"
    doc.add_picture(io.BytesIO(_png_bytes(noise=True)))
    doc.save(buffer := io.BytesIO())
    path = out_dir / "samples" / "docx_table_image"
    path.mkdir(parents=True, exist_ok=True)
    file_path = path / "budget.docx"
    file_path.write_bytes(buffer.getvalue())

    gold = _gold(
        "docx_table_image",
        "budget",
        text="Budget Sheet\nBudget overview by department.\nDept | Budget\nR&D | 2000",
        blocks=[
            {"type": "title", "text": "Budget Sheet", "level": 1},
            {"type": "paragraph", "text": "Budget overview by department."},
            {"type": "table", "text": ""},
            {"type": "image", "text": ""},
        ],
        tables=[{"rows": [["Dept", "Budget"], ["R&D", "2000"]]}],
    )
    _write_gold(out_dir, "docx_table_image", "budget", gold)
    return [(file_path, gold)]


def build_multi_page_pptx(out_dir: Path) -> list[tuple[Path, dict]]:
    from pptx import Presentation

    prs = Presentation()
    titles = ["Slide One Plan", "Slide Two Risk", "Slide Three Next"]
    for index, title in enumerate(titles):
        slide = prs.slides.add_slide(prs.slide_layouts[1])
        slide.shapes.title.text = title
        slide.placeholders[1].text = f"Content for slide {index + 1}."
    prs.save(buffer := io.BytesIO())
    path = out_dir / "samples" / "multi_page_pptx"
    path.mkdir(parents=True, exist_ok=True)
    file_path = path / "deck.pptx"
    file_path.write_bytes(buffer.getvalue())

    text = "\n".join(f"{title}\nContent for slide {i + 1}." for i, title in enumerate(titles))
    gold = _gold(
        "multi_page_pptx",
        "deck",
        text=text,
        blocks=[
            block
            for i, title in enumerate(titles)
            for block in (
                {"type": "title", "text": title, "page_no": i + 1},
                {"type": "paragraph", "text": f"Content for slide {i + 1}.", "page_no": i + 1},
            )
        ],
    )
    _write_gold(out_dir, "multi_page_pptx", "deck", gold)
    return [(file_path, gold)]


def build_chart_pptx(out_dir: Path) -> list[tuple[Path, dict]]:
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "Refund Flow"
    body = slide.placeholders[1]
    body.text_frame.text = "Step 1 Apply"
    flow = ["Step 2 Approval", "Step 3 Refund"]
    for line in flow:
        paragraph = body.text_frame.add_paragraph()
        paragraph.text = line
    slide.notes_slide.notes_text_frame.text = "Emphasize the 3-step flow."

    png = _png_bytes(size=(300, 200), noise=False)
    slide.shapes.add_picture(io.BytesIO(png), Inches(6.2), Inches(1.0), Inches(2.6), Inches(1.8))
    prs.save(buffer := io.BytesIO())
    path = out_dir / "samples" / "chart_pptx"
    path.mkdir(parents=True, exist_ok=True)
    file_path = path / "flow.pptx"
    file_path.write_bytes(buffer.getvalue())

    text = "Refund Flow\nStep 1 Apply\nStep 2 Approval\nStep 3 Refund\nEmphasize the 3-step flow."
    gold = _gold(
        "chart_pptx",
        "flow",
        text=text,
        blocks=[
            {"type": "title", "text": "Refund Flow", "page_no": 1},
            {"type": "paragraph", "text": "Step 1 Apply\nStep 2 Approval\nStep 3 Refund", "page_no": 1},
            {"type": "image", "text": "", "page_no": 1},
            {"type": "paragraph", "text": "Emphasize the 3-step flow.", "page_no": 1, "notes": True},
        ],
    )
    _write_gold(out_dir, "chart_pptx", "flow", gold)
    return [(file_path, gold)]


def build_low_quality_scan(out_dir: Path) -> list[tuple[Path, dict]]:
    """低质量扫描：小字号 + 噪点背景 + 倾斜干扰线，考验 OCR 鲁棒性。"""
    import pymupdf
    from PIL import Image, ImageDraw

    lines = ["NOISY SCAN A1", "Amount due 980 CNY", "Reference 2026-Q4"]
    image = Image.new("RGB", (560, 240), (235, 235, 235))
    draw = ImageDraw.Draw(image)
    rnd = random.Random(7)
    for _ in range(240):
        x, y = rnd.randrange(0, 560), rnd.randrange(0, 240)
        draw.point((x, y), fill=(rnd.randrange(180), rnd.randrange(180), rnd.randrange(180)))
    for i, line in enumerate(lines):
        draw.text((20, 28 + i * 40), line, fill=(40, 40, 40))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")

    doc = pymupdf.open()
    page = doc.new_page(width=PAGE_W, height=PAGE_H)
    page.insert_image(pymupdf.Rect(50, 120, 545, 420), stream=buffer.getvalue())
    payload = doc.tobytes()
    doc.close()
    path = _save_pdf(payload, out_dir, "low_quality_scan", "noisy")

    text = "\n".join(lines)
    gold = _gold(
        "low_quality_scan",
        "noisy",
        text=text,
        blocks=[{"type": "paragraph", "text": line} for line in lines],
    )
    gold["requires_ocr"] = True
    gold["low_quality"] = True
    _write_gold(out_dir, "low_quality_scan", "noisy", gold)
    return [(path, gold)]


# 每类样本的 QA 标注：question 用于召回，expected 是"必须命中的原文片段"
# （构造时即知，仍属合成标注）
CATEGORY_QA: dict[str, dict[str, str]] = {
    "plain_pdf": {"question": "How were costs this quarter?", "expected": "Costs remain under control."},
    "two_column_pdf": {"question": "What does the right column say?", "expected": "Right column line 2"},
    "multi_heading_pdf": {"question": "What is Section Two Data about?", "expected": "Body text under section two."},
    "scanned_pdf": {"question": "What is the invoice total?", "expected": "Invoice total is 1250 CNY."},
    "mixed_image_pdf": {"question": "What does the chart below show?", "expected": "The chart below shows quarterly cost."},
    "cross_page_table_pdf": {"question": "What is the VP allowance and approval?", "expected": ["VP", "800 CNY", "Director"]},
    "merged_table_docx": {"question": "What are the East region numbers?", "expected": ["East", "100", "120"]},
    "complex_docx": {"question": "Who does the handbook apply to?", "expected": "This handbook applies to everyone."},
    "docx_table_image": {"question": "What is the R&D budget?", "expected": ["R&D", "2000"]},
    "multi_page_pptx": {"question": "What is the content of slide 2?", "expected": "Content for slide 2."},
    "chart_pptx": {"question": "What are the refund flow steps?", "expected": "Step 2 Approval"},
    "low_quality_scan": {"question": "What is the amount due?", "expected": "Amount due 980 CNY"},
}

BUILDERS: dict[str, Callable[[Path], list[tuple[Path, dict]]]] = {
    "plain_pdf": build_plain_pdf,
    "two_column_pdf": build_two_column_pdf,
    "multi_heading_pdf": build_multi_heading_pdf,
    "scanned_pdf": build_scanned_pdf,
    "mixed_image_pdf": build_mixed_image_pdf,
    "cross_page_table_pdf": build_cross_page_table_pdf,
    "merged_table_docx": build_merged_table_docx,
    "complex_docx": build_complex_docx,
    "docx_table_image": build_docx_table_image,
    "multi_page_pptx": build_multi_page_pptx,
    "chart_pptx": build_chart_pptx,
    "low_quality_scan": build_low_quality_scan,
}


def generate(out_dir: str | Path, categories: list[str] | None = None) -> dict:
    """生成合成样本；返回统计。"""
    out = Path(out_dir)
    chosen = categories or CATEGORIES
    unknown = [name for name in chosen if name not in BUILDERS]
    if unknown:
        raise ValueError(f"未知类别：{unknown}；可用：{CATEGORIES}")

    files: list[Path] = []
    for name in chosen:
        for path, gold in BUILDERS[name](out):
            if name in CATEGORY_QA:
                gold["qa"] = {**CATEGORY_QA[name], "synthetic": True}
                _write_gold(out, name, gold.get("doc_id", name).removeprefix(f"{name}_"), gold)
            files.append(path)

    return {
        "categories": len(chosen),
        "files": len(files),
        "out_dir": str(out),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成 12 类合成评测样本（synthetic）")
    default_out = ROOT / "data" / "eval" / "document_parsing_v2"
    parser.add_argument("--out", default=str(default_out))
    parser.add_argument("--categories", default="all", help="逗号分隔；默认 all")
    args = parser.parse_args(argv)

    chosen = None if args.categories == "all" else [item.strip() for item in args.categories.split(",") if item.strip()]
    report = generate(args.out, chosen)
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
