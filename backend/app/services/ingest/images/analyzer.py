"""图片类型判定：把"装饰图"挡在视觉模型之外，省成本也省时间。

判定只用像素统计，不调模型：
- 尺寸过小（图标级）
- 字节过小
- 灰度/纯色占比过高（分割线、空白块、纯色底）
"""

from __future__ import annotations

import io
from dataclasses import dataclass

MIN_SIDE_PX = 48
MIN_BYTES = 1024
COLOR_STD_THRESHOLD = 6.0  # 灰度标准差低于该值视为纯色/近纯色


@dataclass(slots=True)
class ImageInfo:
    width: int
    height: int
    size_bytes: int
    std_dev: float
    is_decorative: bool
    reason: str = ""


def analyze_image(data: bytes) -> ImageInfo:
    """无法解析的图片按"非装饰"处理（宁可多花一次调用，也不静默丢内容）。"""
    size = len(data)
    try:
        from PIL import Image, ImageStat
    except Exception:  # noqa: BLE001 - 缺 Pillow 时不做判定
        return ImageInfo(0, 0, size, 0.0, False, "no_pillow")

    try:
        with Image.open(io.BytesIO(data)) as image:
            width, height = image.size
            gray = image.convert("L")
            if max(width, height) > 256:  # 降采样，控制统计成本
                scale = 256 / max(width, height)
                gray = gray.resize((max(int(width * scale), 1), max(int(height * scale), 1)))
            std_dev = float(ImageStat.Stat(gray).stddev[0])
    except Exception:  # noqa: BLE001
        return ImageInfo(0, 0, size, 0.0, False, "decode_failed")

    if min(width, height) < MIN_SIDE_PX:
        return ImageInfo(width, height, size, std_dev, True, "too_small")
    if size < MIN_BYTES:
        return ImageInfo(width, height, size, std_dev, True, "few_bytes")
    if std_dev < COLOR_STD_THRESHOLD:
        return ImageInfo(width, height, size, std_dev, True, "uniform_color")
    return ImageInfo(width, height, size, std_dev, False, "")


def is_decorative(data: bytes) -> bool:
    return analyze_image(data).is_decorative
