"""引用解析与校验：抽取 [[n]] 标记，剔除越界编号，计算引用覆盖率。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.core.settings import get_settings
from app.services.retrieve.pipeline import Context

_CITATION = re.compile(r"\[\[(\d{1,2})\]\]")
_SENTENCE_SPLIT = re.compile(r"(?<=[。！？；!?;])")
_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.、)])\s*")
_BLOCK_SPLIT = re.compile(r"\n\s*\n")
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+\S")
QUOTE_PREVIEW_CHARS = 160


def _split_sentences(text: str) -> list[str]:
    """按句末标点切句，并把"只含引用标记"的碎片并回前一句。

    LLM 常把引用写在句号之后（"…是 Milvus。[[1]]"）。若直接按标点切分，
    `[[1]]` 会成为一个独立句子且不含标记，导致单句回答的覆盖率恒为 0.5，
    被误判为"未溯源"。
    """
    fragments = [item.strip() for item in _SENTENCE_SPLIT.split(text) if item.strip()]
    sentences: list[str] = []
    for fragment in fragments:
        if sentences and not _CITATION.sub("", fragment).strip(" \t\n，,、"):
            sentences[-1] += fragment
        else:
            sentences.append(fragment)
    return sentences


def _is_leadin(sentence: str) -> bool:
    """引导句：首行以冒号结尾（"…包括以下字段："），本身不含事实断言。"""
    lines = [line for line in sentence.strip().splitlines() if line.strip()]
    return bool(lines) and lines[0].rstrip().endswith(("：", ":"))


def _is_heading_block(block: str) -> bool:
    """整块只有 Markdown 标题：只是标签，不承载事实，不计入分母。"""
    lines = [line for line in block.splitlines() if line.strip()]
    return bool(lines) and all(_HEADING.match(line) for line in lines)


def _is_list_block(block: str) -> bool:
    """列表块：一半以上的行是列表项。整表在末项标注一次是合法写法。"""
    lines = [line for line in block.splitlines() if line.strip()]
    if not lines:
        return False
    bullets = sum(1 for line in lines if _BULLET.match(line))
    return bullets > 0 and bullets * 2 >= len(lines)


def _units(text: str) -> list[str]:
    """把答案切成计数单元。

    列表块整体算一个单元（整表一次标注），散文块按句切；标题块与
    以冒号结尾的引导句块不承载事实，不计入。
    """
    units: list[str] = []
    for block in _BLOCK_SPLIT.split(text):
        block = block.strip()
        if not block or _is_heading_block(block):
            continue
        if _is_list_block(block):
            if not _CITATION.search(block) and _is_leadin(block):
                continue
            units.append(block)
            continue
        for sentence in _split_sentences(block):
            if not _CITATION.search(sentence) and _is_leadin(sentence):
                continue
            units.append(sentence)
    return units


def _measure_coverage(text: str) -> tuple[int, int]:
    """返回 (被引用覆盖的单元数, 计入统计的单元数)。

    语义：**引用标记覆盖它之前的内容，最后一个标记之前全部算已溯源。**

    这样定是因为模型的实际写法：它把一条结论写成一个小节（标题 + 若干要点），
    只在整节末尾标一次 `[[n]]`，而不是每句话标一次。按句子逐句计数会把这种
    完全有据的回答算成 0.2 左右——12 份语料上实测 12 条域内回答有 5 条被误标
    "未完全溯源"，逐条核对内容后确认全部准确且有据。

    改判后指标回答的是另一个问题：**引用之后是否还有无据内容**。模型先引用、
    再自由发挥（"……[[1]]。此外还需要注意……"）时覆盖率会掉到 0.5 以下，
    这正是值得提醒用户的情形；而"整篇末尾标一次"不再被误判。
    """
    units = _units(text)
    if not units:
        return 0, 0
    last_cited = -1
    for index, unit in enumerate(units):
        if _CITATION.search(unit):
            last_cited = index
    if last_cited < 0:
        return 0, len(units)
    return last_cited + 1, len(units)


@dataclass(slots=True)
class Citation:
    index: int
    parent_id: str
    doc_id: str
    page_no: int
    score: float
    quote: str


@dataclass(slots=True)
class CitationReport:
    answer: str
    citations: list[Citation] = field(default_factory=list)
    invalid_indices: list[int] = field(default_factory=list)
    coverage: float = 0.0
    unsourced: bool = False


def resolve_citations(answer: str, contexts: list[Context]) -> CitationReport:
    valid_range = range(1, len(contexts) + 1)
    used: dict[int, Citation] = {}
    invalid: list[int] = []

    for match in _CITATION.finditer(answer):
        index = int(match.group(1))
        if index not in valid_range:
            invalid.append(index)
            continue
        if index in used:
            continue
        context = contexts[index - 1]
        used[index] = Citation(
            index=index,
            parent_id=context.parent_id,
            doc_id=context.doc_id,
            page_no=context.page_no,
            score=context.score,
            quote=context.text[:QUOTE_PREVIEW_CHARS],
        )

    cleaned = _CITATION.sub(
        lambda match: "" if int(match.group(1)) not in valid_range else match.group(0),
        answer,
    )

    supported, counted = _measure_coverage(cleaned)
    coverage = supported / counted if counted else 0.0

    threshold = get_settings().spec.reranker.coverage_threshold

    return CitationReport(
        answer=cleaned,
        citations=[used[key] for key in sorted(used)],
        invalid_indices=sorted(set(invalid)),
        coverage=round(coverage, 4),
        unsourced=coverage < threshold,
    )


def citation_payload(report: CitationReport) -> list[dict]:
    return [
        {
            "index": item.index,
            "doc_id": item.doc_id,
            "parent_id": item.parent_id,
            "page_no": item.page_no,
            "score": round(item.score, 4),
            "quote": item.quote,
        }
        for item in report.citations
    ]
