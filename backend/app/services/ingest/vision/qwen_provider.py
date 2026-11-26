"""Qwen-VL Provider：走 DashScope 的 OpenAI 兼容端点。

只负责"一次调用"，超时/重试/预算在 `service.py`。
Prompt 要求区分"看到的"和"不确定的"，避免模型补全不存在的细节。
"""

from __future__ import annotations

import base64
import time

from app.services.ingest.vision.base import VisionResult, VisionUnavailableError

DEFAULT_MODEL = "qwen3-vl-plus"

PROMPT = (
    "你是企业文档的图表理解助手。请用简体中文描述这张图片，要求：\n"
    "1) 先给主题（一句话：这是什么图/表/流程）；\n"
    "2) 再列关键对象、对象之间的关系或流程顺序；\n"
    "3) 有数值、图例、单位时一并写出；\n"
    "4) 看不清或无法确认的内容写「不确定」，禁止推测；\n"
    "5) 不要加前缀，不要解释你在做什么，200 字以内。"
)


def _data_url(data: bytes, suffix: str) -> str:
    kind = (suffix or "png").lower().lstrip(".")
    if kind in {"jpg", "jpe"}:
        kind = "jpeg"
    return f"data:image/{kind};base64,{base64.b64encode(data).decode('ascii')}"


class QwenVisionProvider:
    name = "qwen-vl"

    def __init__(self, *, model: str | None = None, timeout: float = 30.0) -> None:
        self._model = model
        self._timeout = timeout

    def _config(self):  # noqa: ANN202
        from app.core.settings import get_settings

        return get_settings()

    @property
    def model(self) -> str:
        if self._model:
            return self._model
        try:
            return self._config().llm.vision_model or DEFAULT_MODEL
        except Exception:  # noqa: BLE001
            return DEFAULT_MODEL

    def is_available(self) -> bool:
        try:
            cfg = self._config()
        except Exception:  # noqa: BLE001
            return False
        if not getattr(cfg.llm, "multimodal_enabled", False):
            return False
        try:
            return bool(cfg.llm.configured)
        except Exception:  # noqa: BLE001
            return False

    def describe(self, data: bytes, suffix: str = "png") -> VisionResult:
        if not data:
            raise VisionUnavailableError("图片内容为空")
        cfg = self._config()
        if not self.is_available():
            raise VisionUnavailableError("视觉模型未配置或未启用")

        from openai import OpenAI

        client = OpenAI(
            api_key=cfg.llm.api_key.get_secret_value(),
            base_url=cfg.llm.base_url,
            timeout=self._timeout,
            max_retries=0,  # 重试由 service 统一控制，避免叠加
        )
        started = time.perf_counter()
        try:
            response = client.chat.completions.create(
                model=self.model,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": PROMPT},
                            {"type": "image_url", "image_url": {"url": _data_url(data, suffix)}},
                        ],
                    }
                ],
                max_tokens=512,
                stream=False,
            )
        except Exception as exc:  # noqa: BLE001
            raise VisionUnavailableError(f"视觉模型调用失败：{type(exc).__name__}") from exc

        description = ""
        if getattr(response, "choices", None):
            description = (response.choices[0].message.content or "").strip()
        return VisionResult(
            description=description,
            model=self.model,
            elapsed_ms=int((time.perf_counter() - started) * 1000),
        )
