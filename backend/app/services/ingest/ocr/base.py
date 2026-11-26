"""OCR Provider 契约。

刻意保持极窄：一个 provider 只负责"图片 -> 文本行 + 置信度"，
并发、超时、重试、页面渲染都在 `service.py`，便于替换引擎。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

Box = tuple[float, float, float, float]  # x0, y0, x1, y1


class OcrUnavailableError(RuntimeError):
    """OCR 引擎不可用（未安装 / 模型缺失 / 初始化失败）。"""


@dataclass(slots=True)
class OcrLine:
    text: str
    bbox: Box
    confidence: float


@dataclass(slots=True)
class OcrResult:
    lines: list[OcrLine] = field(default_factory=list)
    confidence: float = 0.0
    provider: str = ""
    elapsed_ms: int = 0

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines if line.text.strip())

    def low_confidence_lines(self, threshold: float = 0.6) -> list[OcrLine]:
        return [line for line in self.lines if line.confidence < threshold]


class OcrProvider(Protocol):
    name: str

    def is_available(self) -> bool: ...

    def recognize(self, image: object) -> OcrResult: ...
