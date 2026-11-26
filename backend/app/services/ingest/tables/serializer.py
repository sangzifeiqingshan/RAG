"""表格序列化：把 TableBlock 变成"可检索文本"。

用途：向量化只吃文本，但表格行不能拆开。这里生成"主题 + 章节 + 表头 + 每行一句"的
检索文本，原始结构仍保留在 TableBlock 里（两者都不丢）。
"""

from __future__ import annotations

from app.services.ingest.ir.schema import TableBlock


def _header_names(table: TableBlock) -> list[str]:
    if not table.headers:
        return []
    # 多级表头取最后一行作为字段名（最具体），其余行拼前缀
    return [str(cell).strip() for cell in table.headers[-1]]


def _row_sentence(headers: list[str], row: list[str]) -> str:
    parts: list[str] = []
    for index, value in enumerate(row):
        text = str(value).strip()
        if not text:
            continue
        name = headers[index] if index < len(headers) and headers[index] else ""
        parts.append(f"{name}{text}" if name else text)
    return "，".join(parts)


def table_to_retrieval_text(
    table: TableBlock,
    *,
    section_path: list[str] | None = None,
    theme: str | None = None,
) -> str:
    """生成检索文本。空表返回空串（不臆造内容）。"""
    if not table.rows and not table.headers:
        return ""

    lines: list[str] = []
    topic = (theme or table.caption or (section_path[-1] if section_path else "") or "").strip()
    if topic:
        lines.append(f"表格主题：{topic}")
    if section_path:
        lines.append("所属章节：" + " > ".join(section_path))

    headers = _header_names(table)
    if headers:
        lines.append("表头：" + " | ".join(cell for cell in headers if cell))

    if table.rows:
        lines.append("表格内容：")
        for row in table.rows:
            sentence = _row_sentence(headers, row)
            if sentence:
                lines.append(f"- {sentence}")

    return "\n".join(lines)
