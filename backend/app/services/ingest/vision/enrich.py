"""把视觉理解结果补进 IR：只写 `vision_description`，绝不动 `text`。

流程：
  图片块 → 读文件 → 装饰图判定（跳过）→ 视觉服务（缓存优先）→ 写回字段
"""

from __future__ import annotations

from pathlib import Path

from app.services.ingest.images.analyzer import analyze_image
from app.services.ingest.ir.schema import DocumentIR
from app.services.ingest.vision.service import VisionService


def enrich_ir_images(
    ir: DocumentIR,
    service: VisionService | None,
    *,
    skip_decorative: bool = True,
) -> dict[str, int]:
    """原地补全 IR 中的图片描述，返回统计；任何异常只影响单张图。"""
    stats = {
        "images": 0,
        "skipped_missing": 0,
        "skipped_decorative": 0,
        "described": 0,
        "failed": 0,
    }

    for block in ir.blocks:
        if block.block_type not in {"image", "figure"}:
            continue
        image = block.image
        if image is None:
            continue
        stats["images"] += 1

        if not image.image_path:
            stats["skipped_missing"] += 1
            continue
        path = Path(image.image_path)
        if not path.is_file():
            stats["skipped_missing"] += 1
            continue

        try:
            data = path.read_bytes()
        except OSError:
            stats["skipped_missing"] += 1
            continue

        info = analyze_image(data)
        if info.is_decorative:
            image.is_decorative = True
            if skip_decorative:
                stats["skipped_decorative"] += 1
                continue

        if service is None or not service.is_available():
            stats["failed"] += 1
            continue

        result = service.describe(data, path.suffix, image_hash=image.image_hash or None)
        if result is None or not result.description:
            stats["failed"] += 1
            continue

        image.vision_description = result.description
        image.vision_model = result.model
        stats["described"] += 1
        # 注意：不修改 block.text —— 派生内容不得混入原文

    ir.stats["vision"] = stats
    if service is not None:
        ir.stats["vision_calls"] = service.stats.as_dict()
    return stats
