"""多模态图片 Caption：调用视觉模型为图片 / PPT 图表生成中文描述文本。

视觉模型走 DashScope 的 OpenAI 兼容端点（默认 qwen3-vl-plus），与文本生成共用
同一套凭据与 base_url，仅切换模型名与消息形态（含 image_url）。

失败回退：Caption 失败不阻断入库，调用方保留 OCR 文本并置告警，
让文档以纯文本形态入库，而不是整个上传失败。
"""

from __future__ import annotations

import base64
from pathlib import Path

from app.core.settings import get_settings

# 视觉模型默认值，与规格书阶段二「多模态全量 Caption」对应。
# 本账号 DashScope 可用的是 qwen3-vl-plus（qwen-vl-max 返回 Model not exist），
# 可通过环境变量 LLM__VISION_MODEL 覆盖。
DEFAULT_VISION_MODEL = "qwen3-vl-plus"

CAPTION_PROMPT = (
    "你是一个企业文档图表描述助手。请用简体中文描述这张图片/图表的内容，"
    "要求：1) 提取图中所有可见的文字、数字、标题与结论；"
    "2) 若是表格或图表，说明其维度、关键数据与趋势；"
    "3) 若是示意图或截图，概括其表达的主题与要点；"
    "4) 直接输出描述文本，不要加前缀、不要解释、控制在 200 字以内。"
)


class CaptionNotConfiguredError(RuntimeError):
    """未配置视觉模型凭据。"""


def _client():  # noqa: ANN202
    from openai import OpenAI

    cfg = get_settings()
    if not cfg.llm.configured:
        raise CaptionNotConfiguredError("未配置 LLM__API_KEY 或 DASHSCOPE_API_KEY")
    return OpenAI(
        api_key=cfg.llm.api_key.get_secret_value(),
        base_url=cfg.llm.base_url,
        timeout=30,
        max_retries=1,
    )


def _data_url(data: bytes, suffix: str) -> str:
    """把图片字节编码成 data URL。suffix 形如 png / jpeg。"""
    b64 = base64.b64encode(data).decode("ascii")
    kind = (suffix or "png").lower().lstrip(".")
    if kind == "jpg":
        kind = "jpeg"
    return f"data:image/{kind};base64,{b64}"


def caption_bytes(data: bytes, suffix: str, model: str | None = None) -> str:
    """为图片字节生成中文描述。失败时抛异常，由调用方决定回退策略。"""
    cfg = get_settings()
    if not data:
        return ""
    response = _client().chat.completions.create(
        model=model or cfg.llm.vision_model,
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": CAPTION_PROMPT},
                    {"type": "image_url", "image_url": {"url": _data_url(data, suffix)}},
                ],
            }
        ],
        max_tokens=512,
        stream=False,
    )
    if not response.choices:
        return ""
    return (response.choices[0].message.content or "").strip()


def caption_image(path: str | Path, model: str | None = None) -> str:
    """为单张图片文件生成中文描述。失败时抛异常，由调用方决定回退策略。"""
    image_path = Path(path)
    if not image_path.is_file():
        raise FileNotFoundError(f"图片不存在：{image_path}")
    return caption_bytes(image_path.read_bytes(), image_path.suffix.lower(), model)


def _block_payload(block) -> tuple[bytes, str]:  # noqa: ANN001 - ParsedBlock
    if block.image_bytes:
        return block.image_bytes, block.image_suffix or "png"
    if block.image_path:
        path = Path(block.image_path)
        return path.read_bytes(), path.suffix.lower().lstrip(".") or "png"
    return b"", "png"


def enrich_images(parsed, max_images: int = 20):  # noqa: ANN001, ANN201 - ParseResult
    """把解析结果里的图片块补成可检索的中文描述文本。

    设计原则：Caption 失败不阻断入库。关闭多模态、未配置凭据、单张失败，
    都只置告警并保留空文本，让文档以其余文本形态入库。
    返回同一个 ParseResult（原地修改）。
    """
    image_blocks = [block for block in parsed.blocks if block.block_type == "image"]
    if not image_blocks:
        return parsed

    cfg = get_settings()
    if not cfg.llm.multimodal_enabled:
        parsed.warnings.append("多模态描述已关闭（multimodal_enabled=false），图片未生成描述")
        return parsed
    if not cfg.llm.configured:
        parsed.warnings.append("未配置视觉模型凭据，图片未生成描述")
        return parsed

    done = 0
    for block in image_blocks:
        if done >= max_images:
            parsed.warnings.append(f"图片数量超过 {max_images} 张，其余未生成描述")
            break
        try:
            data, suffix = _block_payload(block)
        except Exception as exc:  # noqa: BLE001
            parsed.warnings.append(f"读取图片失败：{type(exc).__name__}")
            continue
        if not data:
            parsed.warnings.append("图片内容为空，未生成描述")
            continue
        try:
            caption = caption_bytes(data, suffix)
        except CaptionNotConfiguredError:
            parsed.warnings.append("未配置视觉模型凭据，图片未生成描述")
            return parsed
        except Exception as exc:  # noqa: BLE001
            parsed.warnings.append(f"图片描述生成失败：{type(exc).__name__}")
            continue
        if caption:
            block.text = f"【图片描述】{caption}"
            done += 1
        else:
            parsed.warnings.append("图片描述为空")
    return parsed
