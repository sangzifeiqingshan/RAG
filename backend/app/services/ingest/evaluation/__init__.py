"""文档解析质量评测（B9）。"""

from app.services.ingest.evaluation.evaluator import evaluate_document, evaluate_samples
from app.services.ingest.evaluation.feedback import (
    Feedback,
    FeedbackLabel,
    build_feedback,
    normalize_label,
    summarize,
)
from app.services.ingest.evaluation.layout_metrics import MatchResult, iou, match_boxes
from app.services.ingest.evaluation.table_metrics import (
    cell_content_accuracy,
    cross_page_continuity,
    structure_similarity,
)
from app.services.ingest.evaluation.text_metrics import (
    block_type_accuracy,
    cer,
    duplicate_rate,
    heading_level_accuracy,
    levenshtein,
    reading_order_accuracy,
    text_completeness,
    wer,
)

__all__ = [
    "Feedback",
    "FeedbackLabel",
    "MatchResult",
    "block_type_accuracy",
    "build_feedback",
    "cell_content_accuracy",
    "duplicate_rate",
    "heading_level_accuracy",
    "duplicate_rate",
    "heading_level_accuracy",
    "cross_page_continuity",
    "cer",
    "evaluate_document",
    "evaluate_samples",
    "iou",
    "levenshtein",
    "match_boxes",
    "normalize_label",
    "reading_order_accuracy",
    "structure_similarity",
    "summarize",
    "text_completeness",
    "text_completeness",
    "wer",
]
