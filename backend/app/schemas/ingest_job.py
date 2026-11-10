"""批量入库任务的接口模型。"""

from __future__ import annotations

from pydantic import BaseModel


class IngestJobItemOut(BaseModel):
    seq: int
    filename: str
    status: str
    doc_id: str
    child_count: int
    written: int
    deleted: int
    error: str
    warnings: list[str]


class IngestJobOut(BaseModel):
    job_id: str
    kb_id: str
    status: str
    total: int
    done: int
    succeeded: int
    failed: int
    current_filename: str
    error: str
    created_at: str
    finished_at: str | None


class IngestJobDetail(IngestJobOut):
    items: list[IngestJobItemOut]
