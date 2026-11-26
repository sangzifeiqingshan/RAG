"""视觉 Provider 契约。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class VisionUnavailableError(RuntimeError):
    """视觉模型不可用（未配置/鉴权失败/服务异常）。"""


@dataclass(slots=True)
class VisionResult:
    description: str
    model: str
    elapsed_ms: int = 0
    from_cache: bool = False


class VisionProvider(Protocol):
    name: str

    def is_available(self) -> bool: ...

    def describe(self, data: bytes, suffix: str) -> VisionResult: ...
