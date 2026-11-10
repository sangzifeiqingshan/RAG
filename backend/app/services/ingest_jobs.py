"""批量入库任务：创建、后台执行、进度查询。

为什么用「进程内单线程池」而不是引入 Celery：
- 当前部署是单进程 uvicorn（start.ps1 启动一个 worker），线程池足够；
- 入库的瓶颈在解析与 GPU 向量化，串行执行反而避免多个任务抢显存；
- 不引入额外中间件，部署成本为零。

限制：多 worker 部署时任务只在接收请求的进程里执行，需要换成真正的外部队列。
任务表里保留 status，重启时由 `mark_interrupted()` 把悬挂任务标为失败。
"""

from __future__ import annotations

import json
import shutil
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from sqlalchemy import select

from app.core.db import open_session
from app.core.logging import get_logger
from app.core.settings import get_settings
from app.models.ingest_job import IngestJob, IngestJobItem
from app.services import knowledge
from app.services.knowledge import KnowledgeError

log = get_logger("services.ingest_jobs")

# 串行执行：入库会调用本地 bge-m3，并发只会互相抢显存
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ingest-job")


def _job_dir(job_id: str) -> Path:
    return get_settings().upload_dir / "_jobs" / job_id


def create_job(
    session,
    *,
    kb_id: str,
    owner_id: int,
    files: list[tuple[str, bytes]],
    chunk_size: int = 300,
    chunk_overlap: int = 60,
    retrieval_mode: str = "hybrid",
) -> IngestJob:
    """把上传的字节落到临时目录并建任务，立即返回（不等待解析）。"""
    job_id = f"job_{uuid.uuid4().hex[:12]}"
    target = _job_dir(job_id)
    target.mkdir(parents=True, exist_ok=True)

    job = IngestJob(
        job_id=job_id,
        kb_id=kb_id,
        owner_id=owner_id,
        status="pending",
        total=len(files),
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        retrieval_mode=retrieval_mode,
    )
    session.add(job)
    for seq, (filename, payload) in enumerate(files):
        tmp_path = target / f"{seq:04d}.part"
        tmp_path.write_bytes(payload)
        session.add(
            IngestJobItem(
                job_id=job_id,
                seq=seq,
                filename=filename,
                tmp_path=str(tmp_path),
                status="pending",
            )
        )
    session.commit()
    session.refresh(job)

    _executor.submit(_run, job_id)
    log.info("入库任务已创建 job={} files={}", job_id, len(files))
    return job


def _bump(session, job_id: str, ok: bool) -> None:
    job = session.get(IngestJob, job_id)
    if job is None:
        return
    job.done = job.done + 1
    if ok:
        job.succeeded = job.succeeded + 1
    else:
        job.failed = job.failed + 1
    session.commit()


def _fail_item(session, job_id: str, item_id: int, message: str) -> None:
    item = session.get(IngestJobItem, item_id)
    if item is not None:
        item.status = "failed"
        item.error = message[:2000]
        session.commit()


def _process_item(
    session,
    *,
    job_id: str,
    item_id: int,
    kb_id: str,
    owner_id: int,
    filename: str,
    tmp_path: str,
    chunk_size: int,
    chunk_overlap: int,
    retrieval_mode: str,
) -> bool:
    job = session.get(IngestJob, job_id)
    if job is not None:
        job.current_filename = filename
        session.commit()

    try:
        payload = Path(tmp_path).read_bytes()
        kb = knowledge.get_kb(session, kb_id, owner_id)
        doc, written, deleted, warnings = knowledge.ingest_document(
            session,
            kb=kb,
            owner_id=owner_id,
            filename=filename,
            payload=payload,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
            retrieval_mode=retrieval_mode,
        )
    except KnowledgeError as exc:
        session.rollback()
        _fail_item(session, job_id, item_id, str(exc))
        return False
    except Exception as exc:  # noqa: BLE001 - 单文件失败不能拖垮整个任务
        session.rollback()
        log.exception("入库任务单文件失败 job={} file={}", job_id, filename)
        _fail_item(session, job_id, item_id, f"{type(exc).__name__}: {exc}")
        return False

    item = session.get(IngestJobItem, item_id)
    if item is not None:
        item.status = "ok"
        item.doc_id = doc.doc_id
        item.written = written
        item.deleted = deleted
        item.child_count = written
        item.warnings = json.dumps(warnings, ensure_ascii=False)
        session.commit()
    return True


def _finish(session, job_id: str) -> None:
    job = session.get(IngestJob, job_id)
    if job is None:
        return
    if job.failed == 0:
        job.status = "done"
    elif job.succeeded == 0:
        job.status = "failed"
    else:
        job.status = "partial"
    job.current_filename = ""
    job.finished_at = datetime.now()
    session.commit()
    log.info(
        "入库任务结束 job={} status={} ok={} failed={}",
        job_id,
        job.status,
        job.succeeded,
        job.failed,
    )


def _run(job_id: str) -> None:
    """后台执行入口。所有异常都必须在这里收口，否则任务会永远停在 running。"""
    try:
        with open_session() as session:
            job = session.get(IngestJob, job_id)
            if job is None:
                log.warning("入库任务不存在 job={}", job_id)
                return
            job.status = "running"
            session.commit()

            kb_id = job.kb_id
            owner_id = job.owner_id
            chunk_size = job.chunk_size
            chunk_overlap = job.chunk_overlap
            retrieval_mode = job.retrieval_mode

            rows = list(
                session.scalars(
                    select(IngestJobItem)
                    .where(IngestJobItem.job_id == job_id)
                    .order_by(IngestJobItem.seq)
                )
            )
            targets = [(row.id, row.filename, row.tmp_path) for row in rows]

            for item_id, filename, tmp_path in targets:
                ok = _process_item(
                    session,
                    job_id=job_id,
                    item_id=item_id,
                    kb_id=kb_id,
                    owner_id=owner_id,
                    filename=filename,
                    tmp_path=tmp_path,
                    chunk_size=chunk_size,
                    chunk_overlap=chunk_overlap,
                    retrieval_mode=retrieval_mode,
                )
                _bump(session, job_id, ok)

            _finish(session, job_id)
    except Exception as exc:  # noqa: BLE001
        log.exception("入库任务异常 job={}", job_id)
        try:
            with open_session() as session:
                job = session.get(IngestJob, job_id)
                if job is not None:
                    job.status = "failed"
                    job.error = f"{type(exc).__name__}: {exc}"[:2000]
                    job.current_filename = ""
                    job.finished_at = datetime.now()
                    session.commit()
        except Exception:  # noqa: BLE001
            log.exception("入库任务失败状态回写失败 job={}", job_id)
    finally:
        shutil.rmtree(_job_dir(job_id), ignore_errors=True)


def mark_interrupted() -> int:
    """启动时把上次进程退出时未完成的任务标为失败，避免永远显示「进行中」。"""
    with open_session() as session:
        rows = list(
            session.scalars(select(IngestJob).where(IngestJob.status.in_(("pending", "running"))))
        )
        for job in rows:
            job.status = "failed"
            job.error = "服务重启，任务中断，请重新上传"
            job.current_filename = ""
            job.finished_at = datetime.now()
        session.commit()
        return len(rows)
