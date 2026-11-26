"""RapidOCR（onnxruntime）Provider：本地、CPU 可跑、无需外网。

懒加载：只有第一次 recognize 才初始化引擎（首次会加载模型，明显变慢）。
不可用时抛 OcrUnavailableError，由上层降级，绝不阻断入库。
"""

from __future__ import annotations

import time

from app.services.ingest.ocr.base import OcrLine, OcrResult, OcrUnavailableError


class RapidOcrProvider:
    name = "rapidocr"

    def __init__(self, *, min_confidence: float = 0.0) -> None:
        self._engine = None
        self._min_confidence = min_confidence

    def is_available(self) -> bool:
        try:
            import rapidocr_onnxruntime  # noqa: F401
        except Exception:  # noqa: BLE001 - 缺依赖/权重都视为不可用
            return False
        return True

    def _get_engine(self):  # noqa: ANN202
        if self._engine is not None:
            return self._engine
        try:
            from rapidocr_onnxruntime import RapidOCR
        except Exception as exc:  # noqa: BLE001
            raise OcrUnavailableError(f"RapidOCR 未安装：{exc}") from exc
        try:
            self._engine = RapidOCR()
        except Exception as exc:  # noqa: BLE001
            raise OcrUnavailableError(f"RapidOCR 初始化失败：{exc}") from exc
        return self._engine

    def recognize(self, image: object) -> OcrResult:
        """image 支持 numpy 数组（BGR）或本地图片路径。"""
        engine = self._get_engine()
        started = time.perf_counter()
        try:
            raw, _ = engine(image)
        except Exception as exc:  # noqa: BLE001
            raise OcrUnavailableError(f"RapidOCR 识别失败：{exc}") from exc

        lines: list[OcrLine] = []
        for item in raw or []:
            try:
                box, text, score = item[0], item[1], float(item[2])
            except Exception:  # noqa: BLE001 - 单行解析失败跳过
                continue
            if not str(text).strip() or score < self._min_confidence:
                continue
            xs = [float(point[0]) for point in box]
            ys = [float(point[1]) for point in box]
            lines.append(
                OcrLine(
                    text=str(text).strip(),
                    bbox=(min(xs), min(ys), max(xs), max(ys)),
                    confidence=score,
                )
            )

        confidence = sum(line.confidence for line in lines) / len(lines) if lines else 0.0
        return OcrResult(
            lines=lines,
            confidence=confidence,
            provider=self.name,
            elapsed_ms=int((time.perf_counter() - started) * 1000),
        )
