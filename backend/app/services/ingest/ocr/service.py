"""OCR 服务：页面渲染 + 并发 + 超时 + 重试 + 坐标回缩。

坐标约定：Provider 返回的是"渲染图上的像素坐标"，本服务统一换算回 PDF 页面坐标（pt），
下游 IR 的 bbox 只接受页面坐标。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass

from app.services.ingest.ocr.base import OcrProvider, OcrResult, OcrUnavailableError

DEFAULT_DPI = 200
DEFAULT_TIMEOUT_S = 30.0
DEFAULT_RETRIES = 1


def render_page_image(page, dpi: int = DEFAULT_DPI) -> bytes:
    """把 PDF 页面渲染成 PNG 字节（灰度更省内存）。"""
    import pymupdf

    matrix = pymupdf.Matrix(dpi / 72, dpi / 72)
    pix = page.get_pixmap(matrix=matrix, alpha=False)
    return pix.tobytes("png")


@dataclass(slots=True)
class OcrPageResult:
    text: str
    confidence: float
    provider: str
    elapsed_ms: int
    lines: list


class OcrService:
    """把 provider 包成"可超时、可重试、可并发"的服务。"""

    def __init__(
        self,
        provider: OcrProvider,
        *,
        max_workers: int = 2,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        retries: int = DEFAULT_RETRIES,
        dpi: int = DEFAULT_DPI,
    ) -> None:
        self.provider = provider
        self.timeout_s = timeout_s
        self.retries = max(int(retries), 0)
        self.dpi = dpi
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="ocr")

    # ---------- 生命周期 ----------

    def is_available(self) -> bool:
        try:
            return bool(self.provider.is_available())
        except Exception:  # noqa: BLE001
            return False

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)

    def __enter__(self) -> OcrService:
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    # ---------- 识别 ----------

    def recognize(self, image: object) -> OcrResult:
        """带超时与重试的单图识别；失败抛 OcrUnavailableError 由调用方降级。"""
        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            future = self._pool.submit(self.provider.recognize, image)
            try:
                return future.result(timeout=self.timeout_s)
            except FutureTimeout:
                last_error = OcrUnavailableError(f"OCR 超时（>{self.timeout_s}s，第 {attempt + 1} 次）")
            except OcrUnavailableError as exc:
                raise exc
            except Exception as exc:  # noqa: BLE001
                last_error = OcrUnavailableError(f"OCR 失败：{type(exc).__name__}")
        raise last_error or OcrUnavailableError("OCR 失败")

    def ocr_page(self, page) -> OcrResult:
        """渲染并识别，bbox 从像素坐标换算回 PDF 页面坐标。"""
        image = render_page_image(page, self.dpi)
        result = self.recognize(image)
        scale = 72.0 / float(self.dpi)
        for line in result.lines:
            x0, y0, x1, y1 = line.bbox
            line.bbox = (x0 * scale, y0 * scale, x1 * scale, y1 * scale)
        return result
