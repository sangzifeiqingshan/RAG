"""视觉理解：Provider + 缓存 + 服务（超时/重试/预算）。

与旧 `ingest/caption.py` 的区别：
- 旧：全图都调、串行、无缓存、无模型版本记录、结果直接写进 `block.text`；
- 新：只对"非装饰图"调用、有 hash 缓存、记录模型与耗时、结果只写 `vision_description`。
"""

from app.services.ingest.vision.base import VisionProvider, VisionResult, VisionUnavailableError
from app.services.ingest.vision.cache import VisionCache
from app.services.ingest.vision.enrich import enrich_ir_images
from app.services.ingest.vision.qwen_provider import QwenVisionProvider
from app.services.ingest.vision.service import VisionService

__all__ = [
    "QwenVisionProvider",
    "VisionCache",
    "VisionProvider",
    "VisionResult",
    "VisionService",
    "VisionUnavailableError",
    "enrich_ir_images",
]
