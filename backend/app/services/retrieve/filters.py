"""检索前置过滤：把用户上下文与请求过滤条件编译成 Milvus expr。

权限过滤是唯一入口，必须在三路召回之前注入。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_SAFE_TOKEN = re.compile(r"^[A-Za-z0-9_\-\u4e00-\u9fff]{1,64}$")

# 版本过滤最多覆盖的文档数：Milvus expr 过长会有性能与解析风险
MAX_VERSION_DOCS = 500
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
    # 仅在"确定只看某一版"时使用（如新旧解析对照）。日常检索不应传：
    # 不同文档的 active_version 可能不同，全局 version == N 会漏掉其他文档。
    version: int | None = None
    # P1：按文档各自的 active_version 过滤（key=doc_id）。由调用方从
    # document_parse_state 组装； legacy 文档（无状态行）按 version=1 兜底。
    doc_versions: dict[str, int] | None = None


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
        if filters.version is not None:
            if filters.version < 1:
                raise FilterError(f"非法版本号：{filters.version}")
            clauses.append(f"version == {int(filters.version)}")
        if filters.doc_versions:
            if len(filters.doc_versions) > MAX_VERSION_DOCS:
                raise FilterError(
                    f"版本过滤文档数超过上限 {MAX_VERSION_DOCS}，请缩小知识库范围"
                )
            clause = build_doc_version_clause(filters.doc_versions)
            if clause:
                clauses.append(f"({clause})")

    return " and ".join(clauses)


def build_doc_version_clause(doc_versions: dict[str, int]) -> str:
    """多文档"各取自己的 active_version"的过滤片段。

    为什么需要它：`version == N` 是全局的，而不同文档的 active_version 可能不同
    （有的解析到 v3，有的还是 v1）。必须按 doc_id 分别约束：

        (doc_id == "a" and version == 3) or (doc_id == "b" and version == 1)

    空映射返回空串（表示不加版本约束）。
    """
    if not doc_versions:
        return ""

    parts: list[str] = []
    for doc_id, version in sorted(doc_versions.items()):
        if version < 1:
            raise FilterError(f"非法版本号：{doc_id}={version}")
        parts.append(f"(doc_id == {_quote(doc_id)} and version == {int(version)})")
    return " or ".join(parts)
