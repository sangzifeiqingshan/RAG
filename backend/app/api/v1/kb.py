"""知识库、文档上传解析、分块管理接口。"""

from __future__ import annotations

import json
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile, status
from sqlalchemy import select

from app.core.deps import CurrentUser, DbSession
from app.core.logging import get_logger
from app.core.permissions import KbWriteDep
from app.models.ingest_job import IngestJob, IngestJobItem
from app.schemas.ingest_job import IngestJobDetail, IngestJobItemOut, IngestJobOut
from app.schemas.kb import (
    BatchUploadItem,
    BatchUploadResult,
    ChunkOut,
    ChunkPage,
    ChunkUpdate,
    DocumentOut,
    FaqCreate,
    FaqOut,
    FaqUpdate,
    KbCreate,
    KbOut,
    KbUpdate,
    UploadResult,
)
from app.services import ingest_jobs, knowledge
from app.services.knowledge import KnowledgeError

router = APIRouter(prefix="/api/v1", tags=["知识库"])
log = get_logger("api.kb")


def _kb_out(kb) -> KbOut:
    return KbOut(
        kb_id=kb.kb_id,
        name=kb.name,
        description=kb.description,
        doc_count=kb.doc_count,
        chunk_count=kb.chunk_count,
        created_at=knowledge.iso_time(kb.created_at),
    )


def _doc_out(doc) -> DocumentOut:
    return DocumentOut(
        doc_id=doc.doc_id,
        kb_id=doc.kb_id,
        filename=doc.filename,
        doc_type=doc.doc_type,
        file_size=doc.file_size,
        status=doc.status,
        error_message=doc.error_message,
        page_count=doc.page_count,
        parent_count=doc.parent_count,
        child_count=doc.child_count,
        chunk_size=doc.chunk_size,
        chunk_overlap=doc.chunk_overlap,
        retrieval_mode=doc.retrieval_mode,
        created_at=knowledge.iso_time(doc.created_at),
    )


def _chunk_out(chunk) -> ChunkOut:
    return ChunkOut(
        chunk_id=chunk.chunk_id,
        doc_id=chunk.doc_id,
        parent_id=chunk.parent_id,
        ordinal=chunk.ordinal,
        text=chunk.text,
        page_no=chunk.page_no,
        char_start=chunk.char_start,
        char_end=chunk.char_end,
        token_count=chunk.token_count,
        edited=chunk.edited,
    )


def _fail(exc: KnowledgeError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.get("/kb", response_model=list[KbOut], summary="知识库列表")
def list_knowledge_bases(db: DbSession, user: CurrentUser) -> list[KbOut]:
    return [_kb_out(item) for item in knowledge.list_kbs(db, user.id)]


@router.post("/kb", response_model=KbOut, status_code=status.HTTP_201_CREATED, summary="创建知识库")
def create_knowledge_base(payload: KbCreate, db: DbSession, user: CurrentUser, _: KbWriteDep) -> KbOut:
    try:
        kb = knowledge.create_kb(db, user.id, payload.name, payload.description)
    except KnowledgeError as exc:
        raise _fail(exc) from exc
    return _kb_out(kb)


@router.patch("/kb/{kb_id}", response_model=KbOut, summary="重命名知识库")
def update_knowledge_base(kb_id: str, payload: KbUpdate, db: DbSession, user: CurrentUser, _: KbWriteDep) -> KbOut:
    try:
        kb = knowledge.get_kb(db, kb_id, user.id)
    except KnowledgeError as exc:
        raise _fail(exc) from exc
    if payload.name is not None:
        kb.name = payload.name.strip()
    if payload.description is not None:
        kb.description = payload.description.strip()
    db.commit()
    db.refresh(kb)
    return _kb_out(kb)


@router.delete("/kb/{kb_id}", status_code=status.HTTP_204_NO_CONTENT, summary="删除知识库")
def delete_knowledge_base(kb_id: str, db: DbSession, user: CurrentUser, _: KbWriteDep) -> None:
    try:
        knowledge.delete_kb(db, kb_id, user.id)
    except KnowledgeError as exc:
        raise _fail(exc) from exc


@router.get("/kb/{kb_id}/documents", response_model=list[DocumentOut], summary="知识库文档列表")
def list_documents(kb_id: str, db: DbSession, user: CurrentUser) -> list[DocumentOut]:
    try:
        docs = knowledge.list_documents(db, kb_id, user.id)
    except KnowledgeError as exc:
        raise _fail(exc) from exc
    return [_doc_out(item) for item in docs]


@router.post(
    "/kb/{kb_id}/documents",
    response_model=UploadResult,
    status_code=status.HTTP_201_CREATED,
    summary="上传文档并解析入库",
)
def upload_document(
    kb_id: str,
    db: DbSession,
    user: CurrentUser,
    _: KbWriteDep,
    file: Annotated[UploadFile, File(description="PDF / PPTX / DOCX / MD / TXT / 图片")],
    chunk_size: Annotated[int, Form(ge=80, le=1200)] = 300,
    chunk_overlap: Annotated[int, Form(ge=0, le=600)] = 60,
    retrieval_mode: Annotated[str, Form(pattern="^(dense|hybrid)$")] = "hybrid",
) -> UploadResult:
    try:
        kb = knowledge.get_kb(db, kb_id, user.id)
    except KnowledgeError as exc:
        raise _fail(exc) from exc

    payload = file.file.read()
    try:
        doc, written, deleted, warnings = knowledge.ingest_document(
            db,
            kb=kb,
            owner_id=user.id,
            filename=file.filename or "未命名",
            payload=payload,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
            retrieval_mode=retrieval_mode,
        )
    except KnowledgeError as exc:
        raise _fail(exc) from exc
    except Exception as exc:  # noqa: BLE001
        log.exception("文档入库失败：{}", file.filename)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"文档入库失败：{type(exc).__name__}",
        ) from exc

    return UploadResult(document=_doc_out(doc), written=written, deleted=deleted, warnings=warnings)


MAX_BATCH_FILES = 200


@router.post(
    "/kb/{kb_id}/documents/batch",
    response_model=BatchUploadResult,
    summary="批量上传文档并解析入库（整目录）",
)
def upload_documents_batch(
    kb_id: str,
    db: DbSession,
    user: CurrentUser,
    _: KbWriteDep,
    files: Annotated[list[UploadFile], File(description="一次上传多个文档")],
    chunk_size: Annotated[int, Form(ge=80, le=1200)] = 300,
    chunk_overlap: Annotated[int, Form(ge=0, le=600)] = 60,
    retrieval_mode: Annotated[str, Form(pattern="^(dense|hybrid)$")] = "hybrid",
) -> BatchUploadResult:
    """逐个文件入库：单个文件失败不影响其余文件，结果按文件返回。"""
    try:
        knowledge.get_kb(db, kb_id, user.id)
    except KnowledgeError as exc:
        raise _fail(exc) from exc

    if not files:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="没有收到任何文件")
    if len(files) > MAX_BATCH_FILES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"单次最多上传 {MAX_BATCH_FILES} 个文件，请分批上传",
        )

    items: list[BatchUploadItem] = []
    for file in files:
        name = file.filename or "未命名"
        # 每轮重取 kb：上一轮失败 rollback 会令 ORM 对象过期
        kb = knowledge.get_kb(db, kb_id, user.id)
        try:
            doc, written, deleted, warnings = knowledge.ingest_document(
                db,
                kb=kb,
                owner_id=user.id,
                filename=name,
                payload=file.file.read(),
                chunk_size=chunk_size,
                chunk_overlap=chunk_overlap,
                retrieval_mode=retrieval_mode,
            )
        except KnowledgeError as exc:
            db.rollback()
            items.append(BatchUploadItem(filename=name, ok=False, error=str(exc)))
            continue
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            log.exception("批量入库失败：{}", name)
            items.append(
                BatchUploadItem(filename=name, ok=False, error=f"{type(exc).__name__}: {exc}")
            )
            continue

        items.append(
            BatchUploadItem(
                filename=name,
                ok=True,
                doc_id=doc.doc_id,
                written=written,
                deleted=deleted,
                child_count=doc.child_count,
                warnings=warnings,
            )
        )

    succeeded = sum(1 for item in items if item.ok)
    return BatchUploadResult(
        total=len(items), succeeded=succeeded, failed=len(items) - succeeded, items=items
    )


# ---------------------------------------------------------------- 批量入库任务（异步）


def _job_out(job: IngestJob) -> IngestJobOut:
    return IngestJobOut(
        job_id=job.job_id,
        kb_id=job.kb_id,
        status=job.status,
        total=job.total,
        done=job.done,
        succeeded=job.succeeded,
        failed=job.failed,
        current_filename=job.current_filename,
        error=job.error,
        created_at=knowledge.iso_time(job.created_at),
        finished_at=knowledge.iso_time(job.finished_at) if job.finished_at else None,
    )


def _job_item_out(item: IngestJobItem) -> IngestJobItemOut:
    try:
        warnings = json.loads(item.warnings or "[]")
    except json.JSONDecodeError:
        warnings = []
    return IngestJobItemOut(
        seq=item.seq,
        filename=item.filename,
        status=item.status,
        doc_id=item.doc_id,
        child_count=item.child_count,
        written=item.written,
        deleted=item.deleted,
        error=item.error,
        warnings=warnings,
    )


@router.post(
    "/kb/{kb_id}/documents/jobs",
    response_model=IngestJobOut,
    status_code=status.HTTP_202_ACCEPTED,
    summary="创建批量入库任务（后台执行，立即返回）",
)
def create_ingest_job(
    kb_id: str,
    db: DbSession,
    user: CurrentUser,
    _: KbWriteDep,
    files: Annotated[list[UploadFile], File(description="一次上传多个文档")],
    chunk_size: Annotated[int, Form(ge=80, le=1200)] = 300,
    chunk_overlap: Annotated[int, Form(ge=0, le=600)] = 60,
    retrieval_mode: Annotated[str, Form(pattern="^(dense|hybrid)$")] = "hybrid",
) -> IngestJobOut:
    """只接收文件并建任务，解析与向量化在后台串行执行，前端轮询进度。"""
    try:
        knowledge.get_kb(db, kb_id, user.id)
    except KnowledgeError as exc:
        raise _fail(exc) from exc

    if not files:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="没有收到任何文件")
    if len(files) > MAX_BATCH_FILES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"单个任务最多 {MAX_BATCH_FILES} 个文件，请分批上传",
        )

    payloads = [(file.filename or "未命名", file.file.read()) for file in files]
    job = ingest_jobs.create_job(
        db,
        kb_id=kb_id,
        owner_id=user.id,
        files=payloads,
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        retrieval_mode=retrieval_mode,
    )
    return _job_out(job)


@router.get(
    "/kb/{kb_id}/documents/jobs/{job_id}",
    response_model=IngestJobDetail,
    summary="查询批量入库任务进度",
)
def get_ingest_job(kb_id: str, job_id: str, db: DbSession, user: CurrentUser) -> IngestJobDetail:
    job = db.scalar(
        select(IngestJob).where(
            IngestJob.job_id == job_id,
            IngestJob.kb_id == kb_id,
            IngestJob.owner_id == user.id,
        )
    )
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="任务不存在或无权访问")

    items = list(
        db.scalars(
            select(IngestJobItem).where(IngestJobItem.job_id == job_id).order_by(IngestJobItem.seq)
        )
    )
    return IngestJobDetail(
        **_job_out(job).model_dump(),
        items=[_job_item_out(item) for item in items],
    )


@router.get(
    "/kb/{kb_id}/documents/jobs",
    response_model=list[IngestJobOut],
    summary="最近的批量入库任务",
)
def list_ingest_jobs(
    kb_id: str,
    db: DbSession,
    user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
) -> list[IngestJobOut]:
    try:
        knowledge.get_kb(db, kb_id, user.id)
    except KnowledgeError as exc:
        raise _fail(exc) from exc

    rows = db.scalars(
        select(IngestJob)
        .where(IngestJob.kb_id == kb_id, IngestJob.owner_id == user.id)
        .order_by(IngestJob.created_at.desc())
        .limit(limit)
    )
    return [_job_out(job) for job in rows]


@router.get("/documents/{doc_id}", response_model=DocumentOut, summary="文档详情")
def get_document(doc_id: str, db: DbSession, user: CurrentUser) -> DocumentOut:
    try:
        doc = knowledge.get_document(db, doc_id, user.id)
    except KnowledgeError as exc:
        raise _fail(exc) from exc
    return _doc_out(doc)


@router.delete("/documents/{doc_id}", status_code=status.HTTP_204_NO_CONTENT, summary="删除文档")
def delete_document(doc_id: str, db: DbSession, user: CurrentUser, _: KbWriteDep) -> None:
    try:
        knowledge.delete_document(db, doc_id, user.id)
    except KnowledgeError as exc:
        raise _fail(exc) from exc


@router.get("/documents/{doc_id}/chunks", response_model=ChunkPage, summary="文档分块列表")
def list_chunks(
    doc_id: str,
    db: DbSession,
    user: CurrentUser,
    page: int = Query(1, ge=1),
    size: int = Query(10, ge=1, le=100),
) -> ChunkPage:
    try:
        rows, total = knowledge.list_chunks(db, doc_id, user.id, page, size)
    except KnowledgeError as exc:
        raise _fail(exc) from exc
    return ChunkPage(items=[_chunk_out(item) for item in rows], total=total, page=page, size=size)


@router.patch("/chunks/{chunk_id}", response_model=ChunkOut, summary="编辑分块并重建向量")
def update_chunk(chunk_id: str, payload: ChunkUpdate, db: DbSession, user: CurrentUser, _: KbWriteDep) -> ChunkOut:
    try:
        chunk = knowledge.update_chunk(db, chunk_id, user.id, payload.text)
    except KnowledgeError as exc:
        raise _fail(exc) from exc
    return _chunk_out(chunk)


@router.delete("/chunks/{chunk_id}", status_code=status.HTTP_204_NO_CONTENT, summary="删除分块")
def delete_chunk(chunk_id: str, db: DbSession, user: CurrentUser, _: KbWriteDep) -> None:
    try:
        knowledge.delete_chunk(db, chunk_id, user.id)
    except KnowledgeError as exc:
        raise _fail(exc) from exc


# ---------------------------------------------------------------- 标准问答对（FAQ）


def _faq_out(faq) -> FaqOut:
    return FaqOut(
        id=faq.id,
        kb_id=faq.kb_id,
        question=faq.question,
        answer=faq.answer,
        enabled=faq.enabled,
        created_at=knowledge.iso_time(faq.created_at),
    )


@router.get("/kb/{kb_id}/faqs", response_model=list[FaqOut], summary="知识库问答对列表")
def list_faqs(kb_id: str, db: DbSession, user: CurrentUser) -> list[FaqOut]:
    try:
        return [_faq_out(item) for item in knowledge.list_faqs(db, kb_id, user.id)]
    except KnowledgeError as exc:
        raise _fail(exc) from exc


@router.post(
    "/kb/{kb_id}/faqs",
    response_model=FaqOut,
    status_code=status.HTTP_201_CREATED,
    summary="新增问答对",
)
def create_faq(kb_id: str, payload: FaqCreate, db: DbSession, user: CurrentUser, _: KbWriteDep) -> FaqOut:
    try:
        faq = knowledge.create_faq(db, kb_id, user.id, payload.question, payload.answer)
        return _faq_out(faq)
    except KnowledgeError as exc:
        raise _fail(exc) from exc


@router.patch("/faqs/{faq_id}", response_model=FaqOut, summary="编辑问答对")
def update_faq(faq_id: int, payload: FaqUpdate, db: DbSession, user: CurrentUser, _: KbWriteDep) -> FaqOut:
    try:
        faq = knowledge.update_faq(
            db, faq_id, user.id, payload.question, payload.answer, payload.enabled
        )
        return _faq_out(faq)
    except KnowledgeError as exc:
        raise _fail(exc) from exc


@router.delete("/faqs/{faq_id}", status_code=status.HTTP_204_NO_CONTENT, summary="删除问答对")
def delete_faq(faq_id: int, db: DbSession, user: CurrentUser, _: KbWriteDep) -> None:
    try:
        knowledge.delete_faq(db, faq_id, user.id)
    except KnowledgeError as exc:
        raise _fail(exc) from exc
