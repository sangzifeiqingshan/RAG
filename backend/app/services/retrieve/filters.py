"""检索前置过滤：把用户上下文与请求过滤条件编译成 Milvus expr。

权限过滤是唯一入口，必须在三路召回之前注入。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_SAFE_TOKEN = re.compile(r"^[A-Za-z0-9_\-\u4e00-\u9fff]{1,64}$")
_SAFE_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class FilterError(ValueError):
    """过滤条件非法。"""


@dataclass(slots=True)
class UserContext:
    tenant_id: str
    depts: list[str] = field(default_factory=list)
    levels: list[str] = field(default_factory=lambda: ["public", "internal"])
    kb_ids: list[str] = field(default_factory=list)


@dataclass(slots=True)
class QueryFilters:
    dept: list[str] | None = None
    doc_type: list[str] | None = None
    date_from: str | None = None
    date_to: str | None = None


def _quote(value: str, pattern: re.Pattern[str] = _SAFE_TOKEN) -> str:
    if not pattern.fullmatch(value):
        raise FilterError(f"非法过滤值：{value}")
    return f'"{value}"'


def _in_clause(field_name: str, values: list[str]) -> str:
    quoted = ", ".join(_quote(value) for value in values)
    return f"{field_name} in [{quoted}]"


def build_expr(ctx: UserContext, filters: QueryFilters | None = None) -> str:
    """生成 Milvus 过滤表达式。tenant 与 level 强制注入，不接受调用方覆盖。

    空 `kb_ids` 走失败关闭语义：直接拒绝检索。否则脚本类调用在未指定
    知识库时会捞到 MySQL 中无记录的孤儿向量，破坏权限边界。
    """
    if not ctx.tenant_id:
        raise FilterError("缺少 tenant_id，拒绝检索")
    if not ctx.kb_ids:
        raise FilterError("缺少 kb_ids，拒绝检索（失败关闭）")

    clauses = [
        f"tenant_id == {_quote(ctx.tenant_id)}",
        'chunk_type == "child"',
        _in_clause("kb_id", ctx.kb_ids),
    ]
    if ctx.levels:
        clauses.append(_in_clause("level", ctx.levels))
    if ctx.depts:
        clauses.append(_in_clause("dept", ctx.depts))

    if filters is not None:
        if filters.dept:
            clauses.append(_in_clause("dept", filters.dept))
        if filters.doc_type:
            clauses.append(_in_clause("doc_type", filters.doc_type))
        if filters.date_from:
            clauses.append(f"doc_date >= {_quote(filters.date_from, _SAFE_DATE)}")
        if filters.date_to:
            clauses.append(f"doc_date <= {_quote(filters.date_to, _SAFE_DATE)}")

    return " and ".join(clauses)
