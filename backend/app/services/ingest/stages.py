"""入库阶段常量（B8c 预备）：用于任务进度与失败定位。

不引入枚举类，避免与现有 `ingest_jobs.status` 字符串风格冲突；
只负责"阶段顺序 + 进度百分比 + 展示名"三件事。
"""

from __future__ import annotations

STAGES: tuple[str, ...] = (
    "file_inspection",
    "parsing",
    "layout_analysis",
    "ocr",
    "table_extraction",
    "vision_understanding",
    "ir_validation",
    "chunking",
    "embedding",
    "indexing",
    "completed",
)

STAGE_LABELS: dict[str, str] = {
    "file_inspection": "文件校验",
    "parsing": "解析",
    "layout_analysis": "版面分析",
    "ocr": "文字识别",
    "table_extraction": "表格抽取",
    "vision_understanding": "图片理解",
    "ir_validation": "结构校验",
    "chunking": "分块",
    "embedding": "向量化",
    "indexing": "写入索引",
    "completed": "完成",
}

TERMINAL_STAGES: frozenset[str] = frozenset({"completed"})
FAILED_STAGE = "failed"


def is_known_stage(stage: str) -> bool:
    return stage in STAGES or stage == FAILED_STAGE


def stage_index(stage: str) -> int:
    if stage not in STAGES:
        raise ValueError(f"未知阶段：{stage}")
    return STAGES.index(stage)


def progress_percent(stage: str) -> int:
    """阶段 -> 进度百分比（1..100）。失败阶段按 0 处理。"""
    if stage == FAILED_STAGE:
        return 0
    index = stage_index(stage)
    return round((index + 1) / len(STAGES) * 100)


def next_stage(stage: str) -> str | None:
    """下一阶段；已是末态返回 None。"""
    if stage == FAILED_STAGE:
        return None
    index = stage_index(stage)
    return STAGES[index + 1] if index + 1 < len(STAGES) else None


def label_of(stage: str) -> str:
    return STAGE_LABELS.get(stage, stage)
