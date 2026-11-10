"""知识库、文档、分块接口的请求与响应模型。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

RetrievalMode = Literal["dense", "hybrid"]


class KbCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=32)
    description: str = Field(default="", max_length=200)


class KbUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=32)
    description: str | None = Field(default=None, max_length=200)


class KbOut(BaseModel):
    kb_id: str
    name: str
    description: str
    doc_count: int
    chunk_count: int
    created_at: str


class DocumentOut(BaseModel):
    doc_id: str
    kb_id: str
    filename: str
    doc_type: str
    file_size: int
    status: str
    error_message: str
    page_count: int
    parent_count: int
    child_count: int
    chunk_size: int
    chunk_overlap: int
    retrieval_mode: str
    created_at: str


class ParseParams(BaseModel):
    """上传时的解析参数。缺省值取自任务规格文件。"""

    model_config = ConfigDict(extra="forbid")

    chunk_size: int = Field(default=300, ge=80, le=1200)
    chunk_overlap: int = Field(default=60, ge=0, le=600)
    retrieval_mode: RetrievalMode = "hybrid"


class ChunkOut(BaseModel):
    chunk_id: str
    doc_id: str
    parent_id: str
    ordinal: int
    text: str
    page_no: int
    char_start: int
    char_end: int
    token_count: int
    edited: bool


class ChunkPage(BaseModel):
    items: list[ChunkOut]
    total: int
    page: int
    size: int


class ChunkUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=8000)


class UploadResult(BaseModel):
    document: DocumentOut
    written: int
    deleted: int
    warnings: list[str] = Field(default_factory=list)


class BatchUploadItem(BaseModel):
    """批量上传中单个文件的处理结果。"""

    filename: str
    ok: bool
    doc_id: str | None = None
    written: int = 0
    deleted: int = 0
    child_count: int = 0
    error: str | None = None
    warnings: list[str] = Field(default_factory=list)


class BatchUploadResult(BaseModel):
    total: int
    succeeded: int
    failed: int
    items: list[BatchUploadItem]


class FaqCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str = Field(min_length=1, max_length=512)
    answer: str = Field(min_length=1, max_length=8000)


class FaqUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str | None = Field(default=None, min_length=1, max_length=512)
    answer: str | None = Field(default=None, min_length=1, max_length=8000)
    enabled: bool | None = None


class FaqOut(BaseModel):
    id: int
    kb_id: str
    question: str
    answer: str
    enabled: bool
    created_at: str
