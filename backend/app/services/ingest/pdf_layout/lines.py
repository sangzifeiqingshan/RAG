"""行级提取与布局判定（纯函数，便于测试）。

不做任何模型推理：只用字号、粗体、位置、正则和空间关系判定。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# 列表标记：• - · 1. 1、 (1) ① 等
_LIST_PATTERN = re.compile(r"^\s*(?:[•·▪◦\-*]|\(?\d{1,2}[.)、]|[①-⑩])\s*")
# 句末标点 + 长度，用来区分"标题"与"正文短句"
_SENTENCE_END = "。！？；.!?;"


@dataclass(slots=True)
class LayoutLine:
    """一行的版面信息（由 span 聚合而来）。"""

    text: str
    bbox: tuple[float, float, float, float]  # x0, y0, x1, y1（页面坐标，pt）
    size: float
    bold: bool = False
    page_no: int = 1
    block_no: int = 0
    column: int = 0
    order: int = 0
    metadata: dict = field(default_factory=dict)

    @property
    def width(self) -> float:
        return self.bbox[2] - self.bbox[0]

    @property
    def height(self) -> float:
        return self.bbox[3] - self.bbox[1]


@dataclass(slots=True)
class LayoutOptions:
    """布局判定阈值。默认值面向常见中文公文/制度文档。"""

    # 页眉页脚判定：位于页面上下多少比例内
    header_ratio: float = 0.08
    footer_ratio: float = 0.92
    # 标题：字号至少是正文字号的多少倍；粗体时放宽
    title_size_ratio: float = 1.2
    title_size_ratio_bold: float = 1.1
    title_max_chars: int = 60
    # 页眉页脚去重：在多少比例的页面上重复即判为模板文本
    repeat_page_ratio: float = 0.5
    repeat_min_pages: int = 2
    # 两栏判定：左右两侧最少行数
    min_lines_per_column: int = 3
    # 段落合并：行间距超过行高的多少倍视为新段
    paragraph_gap_ratio: float = 1.6
    # 是否尝试抽取表格结构（关闭后与旧版行为一致，表格只表现为文本）
    extract_tables: bool = True


def _normalize_repeat_key(text: str) -> str:
    """把"第 3 页 / Page 3"这类页码差异抹平后再比较。"""
    return re.sub(r"\d+", "#", re.sub(r"\s+", "", text)).strip()


def classify_line(
    line: LayoutLine,
    *,
    page_height: float,
    body_size: float,
    options: LayoutOptions,
) -> str:
    """返回 block_type：header / footer / title / list / paragraph。"""
    _, y0, _, y1 = line.bbox
    if y1 <= page_height * options.header_ratio:
        return "header"
    if y0 >= page_height * options.footer_ratio:
        return "footer"

    text = line.text.strip()
    if not text:
        return "paragraph"

    ratio = options.title_size_ratio_bold if line.bold else options.title_size_ratio
    looks_like_title = (
        len(text) <= options.title_max_chars
        and not text.endswith(tuple(_SENTENCE_END))
        and (line.size >= body_size * ratio)
    )
    if looks_like_title:
        return "title"

    if _LIST_PATTERN.match(text):
        return "list"
    return "paragraph"


def detect_column_split(
    lines: list[LayoutLine], page_width: float, options: LayoutOptions
) -> float | None:
    """检测双栏分界线；单栏返回 None。

    规则：以页中线为界，若无任何一行跨越中线，且左右各有足够多的行，
    则认为是双栏（返回中线 x）。
    """
    if len(lines) < options.min_lines_per_column * 2:
        return None
    middle = page_width / 2
    for line in lines:
        x0, _, x1, _ = line.bbox
        if x0 < middle < x1 and line.width > page_width * 0.15:
            return None
    left = [line for line in lines if line.bbox[2] <= middle]
    right = [line for line in lines if line.bbox[0] >= middle]
    if len(left) >= options.min_lines_per_column and len(right) >= options.min_lines_per_column:
        return middle
    return None


def order_lines(
    lines: list[LayoutLine], page_width: float, options: LayoutOptions
) -> list[LayoutLine]:
    """给出阅读顺序：双栏按"先左后右"，单栏按"从上到下、从左到右"。"""
    if not lines:
        return []
    split = detect_column_split(lines, page_width, options)
    if split is None:
        for line in lines:
            line.column = 0
        ordered = sorted(lines, key=lambda item: (round(item.bbox[1], 1), item.bbox[0]))
    else:
        for line in lines:
            line.column = 0 if (line.bbox[0] + line.bbox[2]) / 2 < split else 1
        ordered = sorted(lines, key=lambda item: (item.column, round(item.bbox[1], 1), item.bbox[0]))
    for index, line in enumerate(ordered, start=1):
        line.order = index
    return ordered


def count_repeated(lines_by_page: dict[int, list[LayoutLine]]) -> set[str]:
    """找出在多页重复出现的模板文本（页眉页脚/水印）。"""
    counter: dict[str, int] = {}
    for lines in lines_by_page.values():
        seen: set[str] = set()
        for line in lines:
            key = _normalize_repeat_key(line.text)
            if not key or key in seen:
                continue
            seen.add(key)
            counter[key] = counter.get(key, 0) + 1
    return {key for key, count in counter.items() if count > 1}
