"""运行指标接口的响应模型。"""

from __future__ import annotations

from pydantic import BaseModel, Field


class SourceSlice(BaseModel):
    """一条通道的占比。"""

    source: str
    count: int
    ratio: float


class DailyPoint(BaseModel):
    """按天聚合的一个点。"""

    date: str
    total: int
    refused: int
    fast: int


class LatencyBucket(BaseModel):
    """时延分位（毫秒）。"""

    avg: int
    p50: int
    p95: int


class TopQuestion(BaseModel):
    question: str
    count: int


class KbMetricRow(BaseModel):
    kb_id: str
    kb_name: str
    total: int
    faq_hits: int
    cache_hits: int
    rag_hits: int
    faq_ratio: float
    refused: int
    refusal_rate: float
    avg_coverage: float
    latency: LatencyBucket


class MetricsSummary(BaseModel):
    days: int
    total: int
    refused: int
    refusal_rate: float
    unsourced: int
    unsourced_rate: float
    fast_hits: int = Field(description="缓存与 FAQ 命中次数")
    fast_ratio: float = Field(description="快通道占比")
    faq_hits: int = Field(description="问答对命中次数")
    cache_hits: int = Field(description="语义缓存命中次数")
    avg_coverage: float
    latency: LatencyBucket
    retrieval_latency: LatencyBucket
    first_token_latency: LatencyBucket = Field(description="首字时间：检索+prefill 的合计等待")
    by_source: list[SourceSlice]
    daily: list[DailyPoint]
    top_questions: list[TopQuestion]
    faq_candidates: list[TopQuestion] = Field(description="走了大模型的问题，可补成问答对")
