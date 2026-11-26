"""解析质量反馈：只定义标签与校验，落库在 B8 接线时接 `parse_feedback` 表。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

FeedbackLabel = Literal[
    "correct",
    "wrong_text",
    "wrong_table_structure",
    "wrong_ocr",
    "wrong_image_description",
    "wrong_section",
]

VALID_LABELS: frozenset[str] = frozenset(
    {
        "correct",
        "wrong_text",
        "wrong_table_structure",
        "wrong_ocr",
        "wrong_image_description",
        "wrong_section",
    }
)

# 只影响"该不该重新解析"的标签：正确与其他错误分开统计
NEGATIVE_LABELS = VALID_LABELS - {"correct"}


@dataclass(slots=True)
class Feedback:
    doc_id: str
    block_id: str
    label: str
    note: str = ""


def normalize_label(label: str) -> str:
    value = (label or "").strip().lower()
    if value not in VALID_LABELS:
        raise ValueError(f"未知反馈标签：{label}")
    return value


def build_feedback(doc_id: str, block_id: str, label: str, note: str = "") -> Feedback:
    if not doc_id or not block_id:
        raise ValueError("doc_id 与 block_id 不能为空")
    return Feedback(doc_id=doc_id, block_id=block_id, label=normalize_label(label), note=note.strip())


def summarize(feedbacks: list[Feedback]) -> dict[str, float | int]:
    """汇总：正确率与各错误类型的占比（分母=总反馈数）。"""
    total = len(feedbacks)
    if total == 0:
        return {"total": 0, "correct_rate": 0.0}
    correct = sum(1 for item in feedbacks if item.label == "correct")
    result: dict[str, float | int] = {
        "total": total,
        "correct_rate": round(correct / total, 4),
    }
    for label in sorted(NEGATIVE_LABELS):
        count = sum(1 for item in feedbacks if item.label == label)
        if count:
            result[label] = round(count / total, 4)
    return result
