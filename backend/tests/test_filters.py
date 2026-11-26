"""检索过滤表达式单元测试。"""

from __future__ import annotations

import pytest
from app.services.retrieve.filters import (
    FilterError,
    QueryFilters,
    UserContext,
    build_doc_version_clause,
    build_expr,
)


def ctx(**overrides) -> UserContext:
    base = {
        "tenant_id": "t1",
        "depts": ["edu"],
        "levels": ["public", "internal"],
        "kb_ids": ["kb_course_rag"],
    }
    base.update(overrides)
    return UserContext(**base)


def test_always_filters_tenant_and_child() -> None:
    expr = build_expr(ctx())
    assert 'tenant_id == "t1"' in expr
    assert 'chunk_type == "child"' in expr


def test_kb_and_level_and_dept_clauses() -> None:
    expr = build_expr(ctx())
    assert 'kb_id in ["kb_course_rag"]' in expr
    assert 'level in ["public", "internal"]' in expr
    assert 'dept in ["edu"]' in expr


def test_empty_kb_ids_raises_fail_closed() -> None:
    with pytest.raises(FilterError, match="kb_ids"):
        build_expr(ctx(kb_ids=[]))


def test_query_filters_appended() -> None:
    expr = build_expr(
        ctx(),
        QueryFilters(dept=["hr"], doc_type=["pdf"], date_from="2026-01-01", date_to="2026-12-31"),
    )
    assert 'dept in ["hr"]' in expr
    assert 'doc_type in ["pdf"]' in expr
    assert 'doc_date >= "2026-01-01"' in expr
    assert 'doc_date <= "2026-12-31"' in expr


def test_missing_tenant_raises() -> None:
    with pytest.raises(FilterError, match="tenant_id"):
        build_expr(ctx(tenant_id=""))


def test_injection_attempt_rejected() -> None:
    with pytest.raises(FilterError):
        build_expr(ctx(), QueryFilters(dept=['x" or tenant_id != "']))


def test_invalid_date_rejected() -> None:
    with pytest.raises(FilterError):
        build_expr(ctx(), QueryFilters(date_from="2026/01/01"))


def test_clauses_joined_with_and() -> None:
    expr = build_expr(ctx())
    assert " and " in expr
    assert " or " not in expr


# ---------- 版本过滤（v2） ----------


def test_version_filter_is_opt_in() -> None:
    ctx = UserContext(tenant_id="t1", kb_ids=["kb1"])

    assert "version" not in build_expr(ctx)
    assert "version == 3" in build_expr(ctx, QueryFilters(version=3))


def test_version_filter_rejects_invalid_value() -> None:
    ctx = UserContext(tenant_id="t1", kb_ids=["kb1"])
    with pytest.raises(FilterError):
        build_expr(ctx, QueryFilters(version=0))


def test_doc_version_clause_per_document() -> None:
    clause = build_doc_version_clause({"a": 3, "b": 1})

    assert clause == '(doc_id == "a" and version == 3) or (doc_id == "b" and version == 1)'


def test_doc_version_clause_empty_means_no_constraint() -> None:
    assert build_doc_version_clause({}) == ""


def test_doc_version_clause_rejects_bad_input() -> None:
    with pytest.raises(FilterError):
        build_doc_version_clause({"a": 0})
    with pytest.raises(FilterError):
        build_doc_version_clause({"bad id; drop": 2})
