"""OCR 能力：可替换 Provider + 统一服务（并发/超时/重试/置信度）。

默认不启用（`ocr_service=None`），保证不改变现有入库行为与成本。
"""

from app.services.ingest.ocr.base import OcrLine, OcrProvider, OcrResult, OcrUnavailableError
from app.services.ingest.ocr.rapidocr_provider import RapidOcrProvider
from app.services.ingest.ocr.service import OcrService, render_page_image

__all__ = [
    "OcrLine",
    "OcrProvider",
    "OcrResult",
    "OcrService",
    "OcrUnavailableError",
    "RapidOcrProvider",
    "render_page_image",
]
