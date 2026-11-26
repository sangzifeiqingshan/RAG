"""FastAPI 应用入口。"""

from __future__ import annotations

import time
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1 import auth, chat, kb, likes, metrics, sessions, structure, users
from app.core.logging import get_logger, setup_logging
from app.core.settings import get_settings
from app.schemas.task_spec import SpecValidationError


def _warmup(log) -> None:  # noqa: ANN001
    """预加载模型并跑一次真实推理，避免首个请求承担冷启动与内核初始化。"""
    from app.services.ingest.embedder import embed_texts
    from app.services.retrieve.recall import RecallHit, warmup_tokenizer
    from app.services.retrieve.rerank import get_reranker, rerank

    started = time.perf_counter()
    warmup_tokenizer()
    embed_texts(["预热查询", "预热文档片段"])
    get_reranker()
    rerank("预热查询", [RecallHit(chunk_id="warmup", score=0.0, text="预热文档片段")])
    log.info("模型预热完成，耗时 {:.1f}s", time.perf_counter() - started)


@asynccontextmanager
async def lifespan(application: FastAPI):
    cfg = get_settings()
    setup_logging(cfg.log_level, cfg.log_dir)
    log = get_logger("app.main")
    log.info("服务启动 env={} debug={}", cfg.env, cfg.debug)

    try:
        spec = cfg.spec
    except SpecValidationError as exc:
        log.error("任务描述文件校验失败，进程退出\n{}", exc)
        raise SystemExit(2) from exc

    log.info(
        "任务描述加载完成 task_id={} model={} retriever={} fusion={}",
        spec.task_id,
        spec.generator.model,
        spec.retriever.mode,
        spec.retriever.fusion,
    )

    if cfg.warmup_models:
        try:
            _warmup(log)
        except Exception:  # noqa: BLE001
            log.exception("模型预热失败，首个请求将承担冷启动")

    # 上次进程退出时未完成的入库任务不会有线程继续跑，标记失败避免前端永远转圈
    try:
        from app.services.ingest_jobs import mark_interrupted

        interrupted = mark_interrupted()
        if interrupted:
            log.warning("{} 个入库任务因服务重启被标记失败", interrupted)
    except Exception:  # noqa: BLE001
        log.exception("清理悬挂入库任务失败")

    yield
    log.info("服务关闭")


def create_app() -> FastAPI:
    cfg = get_settings()
    application = FastAPI(
        title="企业内容知识问答系统",
        version="0.1.0",
        description="基于混合检索与交叉编码器重排的企业知识库问答服务",
        lifespan=lifespan,
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        # 允许局域网网段（192.168.x.x / 10.x.x.x / 172.16-31.x.x）跨域访问，
        # 便于同事通过本机局域网 IP 直接访问；精确来源仍由 allow_origins 控制。
        allow_origin_regex=r"https?://(localhost|127\.0\.0\.1|"
        r"192\.168\.\d{1,3}\.\d{1,3}|10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
        r"172\.(1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})(:\d+)?",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.get("/healthz", tags=["system"], summary="健康检查")
    async def healthz() -> dict[str, object]:
        current = get_settings()
        spec = current.spec
        return {
            "status": "ok",
            "env": current.env,
            "task_id": spec.task_id,
            "generator_model": spec.generator.model,
            "retriever_mode": spec.retriever.mode,
            "collection": current.collection_name,
            "llm_configured": current.llm.configured,
        }

    application.include_router(auth.router)
    application.include_router(kb.router)
    application.include_router(sessions.router)
    application.include_router(likes.router)
    application.include_router(chat.router)
    application.include_router(metrics.router)
    application.include_router(users.router)
    application.include_router(structure.router)

    return application


app = create_app()
