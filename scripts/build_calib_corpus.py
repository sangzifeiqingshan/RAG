"""生成标定语料：把 docs/calib_corpus/ 下的 Markdown 源文转成多种真实格式。

为什么要造语料：原有标定语料只有 1 份文档、2 个分块，`score_threshold` 与
`coverage_threshold` 两个阈值都建立在这个规模上，泛化性无从判断。本脚本把同一批
内容按不同载体落地（Markdown / PDF / PPTX），使解析器、分块器与检索器都面对更接近
真实的输入：长文档、表格、条款式长句、口语化纪要、要点式课件。

用法：
    uv run python -m scripts.build_calib_corpus
    uv run python -m scripts.build_calib_corpus --out data/calib
"""

from __future__ import annotations

import argparse
import shutil
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT / "docs" / "calib_corpus"
DEFAULT_OUT = ROOT / "data" / "calib"

PAGE_W, PAGE_H = 595.0, 842.0  # A4，单位 pt
MARGIN_X, MARGIN_Y = 56.0, 56.0
BODY_SIZE = 10.5
LINE_HEIGHT = 1.55
CJK_FONT = "china-s"  # PyMuPDF 内置简体中文字体，免外部字体文件


@dataclass(frozen=True)
class DocSpec:
    source: str
    target_format: str
    output_name: str
    note: str


# 载体分布刻意分散：条款式长文用 Markdown，表格密集用 PDF，要点式用 PPTX。
# 同一份内容不会以两种格式同时入库，避免重复语料污染标定。
MANIFEST: tuple[DocSpec, ...] = (
    DocSpec("01_员工手册.md", "md", "员工手册.md", "公文体长文，五级标题"),
    DocSpec("02_财务报销制度.md", "pdf", "财务报销制度.pdf", "表格密集，跨页表格"),
    DocSpec("03_经营分析.md", "pptx", "2026年度经营分析.pptx", "要点式，十页幻灯片"),
    DocSpec("04_数据安全管理办法.md", "md", "数据安全管理办法.md", "条款式长句"),
    DocSpec("06_客服退款SOP.md", "md", "客服退款SOP.md", "步骤式流程"),
    DocSpec("07_产品FAQ.md", "md", "产品FAQ.md", "问答式短段落"),
    DocSpec("08_项目复盘会议纪要.md", "md", "项目复盘会议纪要.md", "口语化，多人发言"),
    DocSpec("09_采购合同.md", "pdf", "采购合同.pdf", "法务条款，编号条款"),
    DocSpec("10_API接口文档.md", "md", "API接口文档.md", "技术文档，代码块与表格"),
    DocSpec("11_新员工培训.md", "pptx", "新员工入职培训.pptx", "要点式，十四页幻灯片"),
    DocSpec("12_设备巡检记录.md", "pdf", "设备巡检记录.pdf", "表格密集，短文档"),
)


def _is_table_row(line: str) -> bool:
    stripped = line.strip()
    return stripped.startswith("|") and stripped.endswith("|")


def _parse_blocks(text: str) -> list[tuple[str, str]]:
    """把 Markdown 粗分成 (类型, 内容) 序列。类型：h1 / h2 / p / table / code。"""
    blocks: list[tuple[str, str]] = []
    buffer: list[str] = []
    table: list[str] = []
    in_code = False

    def flush() -> None:
        if buffer:
            blocks.append(("p", "".join(buffer).strip()))
            buffer.clear()

    def flush_table() -> None:
        if table:
            blocks.append(("table", "\n".join(table)))
            table.clear()

    for raw in text.split("\n"):
        line = raw.rstrip()
        if line.startswith("```"):
            flush()
            flush_table()
            in_code = not in_code
            continue
        if in_code:
            buffer.append(line + "\n")
            continue
        if _is_table_row(line):
            flush()
            table.append(line)
            continue
        flush_table()
        if line.startswith("# "):
            flush()
            blocks.append(("h1", line[2:].strip()))
        elif line.startswith("## "):
            flush()
            blocks.append(("h2", line[3:].strip()))
        elif not line.strip():
            flush()
        else:
            buffer.append(line.strip())
    flush()
    flush_table()
    return [item for item in blocks if item[1]]


def _wrap(text: str, size: float, width: float) -> list[str]:
    """按实际字形宽度做贪心折行，中文逐字、西文按词。"""
    import pymupdf

    font = pymupdf.Font(CJK_FONT)
    lines: list[str] = []
    for paragraph in text.split("\n"):
        if not paragraph:
            lines.append("")
            continue
        current = ""
        for char in paragraph:
            candidate = current + char
            if font.text_length(candidate, fontsize=size) <= width:
                current = candidate
                continue
            # 西文尽量不从词中间断开
            if char.isascii() and char not in " ,.;:!?)]}":
                cut = current.rfind(" ")
                if cut > len(current) * 0.6:
                    lines.append(current[:cut])
                    current = current[cut + 1 :] + char
                    continue
            lines.append(current)
            current = char
        lines.append(current)
    return lines


def _write_pdf(source: Path, target: Path) -> int:
    import pymupdf

    blocks = _parse_blocks(source.read_text(encoding="utf-8"))
    doc = pymupdf.open()
    page = doc.new_page(width=PAGE_W, height=PAGE_H)
    usable_w = PAGE_W - MARGIN_X * 2
    y = MARGIN_Y

    def new_page() -> None:
        nonlocal page, y
        page = doc.new_page(width=PAGE_W, height=PAGE_H)
        y = MARGIN_Y

    def draw(text: str, size: float, *, gap_before: float = 0.0, gap_after: float = 6.0) -> None:
        nonlocal y
        step = size * LINE_HEIGHT
        lines = _wrap(text, size, usable_w)
        need = gap_before + len(lines) * step + gap_after
        if y + need > PAGE_H - MARGIN_Y:
            new_page()
        y += gap_before
        for line in lines:
            if y + step > PAGE_H - MARGIN_Y:
                new_page()
            if line:
                # 用基线定位而非 insert_textbox：矩形高度必须容纳整行，
                # 卡得太紧时 insert_textbox 会返回负值且静默不落字。
                page.insert_text(
                    (MARGIN_X, y + size),
                    line,
                    fontname=CJK_FONT,
                    fontsize=size,
                )
            y += step
        y += gap_after

    for kind, content in blocks:
        if kind == "h1":
            draw(content, 17, gap_before=4, gap_after=12)
        elif kind == "h2":
            draw(content, 12.5, gap_before=8, gap_after=6)
        elif kind == "table":
            rows = [row for row in content.split("\n") if not set(row) <= set("|- ")]
            for row in rows:
                cells = [cell.strip() for cell in row.strip("|").split("|")]
                draw("    ".join(cells), 9.5, gap_after=1.5)
            y += 6
        else:
            draw(content, BODY_SIZE)

    doc.set_metadata({"title": source.stem, "producer": "rag-calib-corpus"})
    doc.save(target, garbage=4, deflate=True)
    pages = doc.page_count
    doc.close()
    return pages


def _write_pptx(source: Path, target: Path) -> int:
    from pptx import Presentation
    from pptx.util import Emu, Pt

    blocks = _parse_blocks(source.read_text(encoding="utf-8"))
    deck = Presentation()
    deck.slide_width = Emu(12192000)  # 16:9
    deck.slide_height = Emu(6858000)
    title_layout = deck.slide_layouts[0]
    body_layout = deck.slide_layouts[1]

    cover = blocks[0] if blocks and blocks[0][0] == "h1" else None
    slides: list[tuple[str, list[str]]] = []
    if cover:
        slides.append((cover[1], []))
    current_title: str | None = None
    current_bullets: list[str] = []

    def flush_slide() -> None:
        nonlocal current_title, current_bullets
        if current_title is not None:
            slides.append((current_title, current_bullets))
        current_title, current_bullets = None, []

    for kind, content in blocks:
        if kind == "h1" and cover and content == cover[1]:
            continue
        if kind == "h2":
            flush_slide()
            current_title = content
        elif kind == "p":
            for line in content.split("\n"):
                cleaned = line.lstrip("-*").strip()
                if cleaned:
                    current_bullets.append(cleaned)
        elif kind == "table":
            rows = [row for row in content.split("\n") if not set(row) <= set("|- ")]
            for row in rows:
                cells = [cell.strip() for cell in row.strip("|").split("|")]
                current_bullets.append(" ｜ ".join(cells))
    flush_slide()

    for index, (title, bullets) in enumerate(slides):
        if index == 0 and cover:
            slide = deck.slides.add_slide(title_layout)
            slide.shapes.title.text = title
            if len(slide.placeholders) > 1:
                slide.placeholders[1].text = "星澜科技"
            continue
        slide = deck.slides.add_slide(body_layout)
        slide.shapes.title.text = title
        frame = slide.placeholders[1].text_frame
        frame.clear()
        if not bullets:
            bullets = [""]
        for position, bullet in enumerate(bullets):
            paragraph = frame.paragraphs[0] if position == 0 else frame.add_paragraph()
            paragraph.text = bullet
            paragraph.font.size = Pt(18)
    deck.save(target)
    return len(slides)


def build(out_dir: Path) -> list[dict[str, object]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.iterdir():
        if stale.is_file():
            stale.unlink()

    report: list[dict[str, object]] = []
    for spec in MANIFEST:
        source = SRC_DIR / spec.source
        if not source.is_file():
            raise FileNotFoundError(f"缺少语料源文件：{source}")
        target = out_dir / spec.output_name
        if spec.target_format == "md":
            shutil.copyfile(source, target)
            pages = 1
        elif spec.target_format == "pdf":
            pages = _write_pdf(source, target)
        elif spec.target_format == "pptx":
            pages = _write_pptx(source, target)
        else:  # pragma: no cover - 清单是静态的
            raise ValueError(f"未知格式：{spec.target_format}")
        report.append(
            {
                "file": target.name,
                "format": spec.target_format,
                "chars": len(source.read_text(encoding="utf-8")),
                "bytes": target.stat().st_size,
                "pages": pages,
                "note": spec.note,
            }
        )
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="生成标定语料")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="输出目录")
    args = parser.parse_args()

    report = build(Path(args.out))
    print(f"\n{'文件':<28}{'格式':<7}{'字符':>7}{'页数':>6}{'大小KB':>9}  说明")
    print("-" * 88)
    for item in report:
        print(
            f"{item['file']:<28}{item['format']:<7}{item['chars']:>7}"
            f"{item['pages']:>6}{item['bytes'] / 1024:>9.1f}  {item['note']}"
        )
    total_chars = sum(int(item["chars"]) for item in report)
    print("-" * 88)
    print(f"共 {len(report)} 份文档，源文本合计 {total_chars} 字符")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
