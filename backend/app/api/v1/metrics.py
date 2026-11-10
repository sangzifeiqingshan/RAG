"""运行指标接口：只读聚合，按当前登录用户隔离，仅管理员可见。"""

from __future__ import annotations

from fastapi import APIRouter, Query

from app.core.deps import CurrentUser, DbSession
from app.core.permissions import AdminDep
from app.schemas.metrics import KbMetricRow, MetricsSummary
from app.services import metrics as metrics_service

router = APIRouter(prefix="/api/v1/metrics", tags=["运行指标"])


@router.get("/summary", response_model=MetricsSummary, summary="问答运行指标汇总")
def metrics_summary(
    db: DbSession,
    user: CurrentUser,
    _: AdminDep,
    days: int = Query(default=7, ge=1, le=90, description="统计最近 N 天（含今天）"),
) -> MetricsSummary:
    data = metrics_service.summary(db, user.id, days)
    return MetricsSummary(**data)


@router.get("/kbs", response_model=list[KbMetricRow], summary="按知识库拆分的指标")
def metrics_by_kb(
    db: DbSession,
    user: CurrentUser,
    _: AdminDep,
    days: int = Query(default=7, ge=1, le=90, description="统计最近 N 天（含今天）"),
) -> list[KbMetricRow]:
    rows = metrics_service.kb_breakdown(db, user.id, days)
    return [KbMetricRow(**row) for row in rows]
