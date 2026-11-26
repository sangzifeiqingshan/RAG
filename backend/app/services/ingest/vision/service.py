"""视觉服务：缓存优先 + 超时 + 重试 + 单文档预算。

设计取舍：
- 失败返回 None 而不是抛异常——图片描述失败不该让整篇入库失败；
- 单文档调用次数有上限（默认 20），防止"图多"的文档把成本打穿；
- 缓存命中不计入预算。
"""

from __future__ import annotations

import hashlib
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass

from app.services.ingest.vision.base import VisionProvider, VisionResult, VisionUnavailableError
from app.services.ingest.vision.cache import VisionCache


@dataclass(slots=True)
class VisionCallStats:
    calls: int = 0
    cache_hits: int = 0
    failures: int = 0
    skipped_budget: int = 0

    def as_dict(self) -> dict[str, int]:
        return {
            "calls": self.calls,
            "cache_hits": self.cache_hits,
            "failures": self.failures,
            "skipped_budget": self.skipped_budget,
        }


class VisionService:
    def __init__(
        self,
        provider: VisionProvider,
        cache: VisionCache | None = None,
        *,
        max_calls_per_doc: int = 20,
        timeout_s: float = 30.0,
        retries: int = 1,
    ) -> None:
        self.provider = provider
        self.cache = cache
        self.max_calls_per_doc = max(int(max_calls_per_doc), 0)
        self.timeout_s = timeout_s
        self.retries = max(int(retries), 0)
        self.stats = VisionCallStats()
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="vision")

    def is_available(self) -> bool:
        try:
            return bool(self.provider.is_available())
        except Exception:  # noqa: BLE001
            return False

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)

    def __enter__(self) -> VisionService:
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    def describe(
        self,
        data: bytes,
        suffix: str = "png",
        *,
        image_hash: str | None = None,
    ) -> VisionResult | None:
        if not data:
            return None
        digest = image_hash or hashlib.sha256(data).hexdigest()

        if self.cache is not None:
            hit = self.cache.get(digest)
            if hit is not None:
                self.stats.cache_hits += 1
                return VisionResult(
                    description=hit.description, model=hit.model, from_cache=True
                )

        # 引擎不可用时不再发起调用（缓存命中仍可用，见上）
        if not self.is_available():
            self.stats.failures += 1
            return None

        if self.stats.calls >= self.max_calls_per_doc:
            self.stats.skipped_budget += 1
            return None

        for attempt in range(self.retries + 1):
            future = self._pool.submit(self.provider.describe, data, suffix)
            try:
                result = future.result(timeout=self.timeout_s)
            except FutureTimeout:
                if attempt >= self.retries:
                    self.stats.failures += 1
                    return None
                continue
            except VisionUnavailableError:
                self.stats.failures += 1
                return None
            except Exception:  # noqa: BLE001
                if attempt >= self.retries:
                    self.stats.failures += 1
                    return None
                continue

            self.stats.calls += 1
            if result.description and self.cache is not None:
                self.cache.put(digest, result.description, result.model)
            return result
        return None
