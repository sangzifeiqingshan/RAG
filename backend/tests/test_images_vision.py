"""B7 测试：图片存储、装饰图判定、视觉缓存与服务、IR 富化。"""

from __future__ import annotations

import io
import random
import time

import pymupdf
import pytest
from app.services.ingest.images.analyzer import analyze_image
from app.services.ingest.images.store import ImageStore
from app.services.ingest.ir import validate
from app.services.ingest.pdf_layout import parse_pdf_layout
from app.services.ingest.vision import (
    VisionCache,
    VisionResult,
    VisionService,
    VisionUnavailableError,
    enrich_ir_images,
)

PAGE_W, PAGE_H = 595.0, 842.0


def png_bytes(*, size=(120, 80), color=(200, 60, 60), noise: bool = False) -> bytes:
    from PIL import Image

    if noise:
        image = Image.new("RGB", size)
        rnd = random.Random(42)
        image.putdata([(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256))
                       for _ in range(size[0] * size[1])])
    else:
        image = Image.new("RGB", size, color)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


# ---------- 存储 ----------


def test_store_is_content_addressed_and_dedupes(tmp_path) -> None:
    store = ImageStore(tmp_path / "images")
    data = png_bytes()

    first = store.save(data, "png")
    second = store.save(data, "png")

    assert first == second
    assert store.saved == 1
    assert store.reused == 1
    assert first.endswith(".png")
    assert "/" + first.split("\\")[-2] + "/" in first.replace("\\", "/")


def test_store_distinguishes_different_bytes(tmp_path) -> None:
    store = ImageStore(tmp_path / "images")
    a = store.save(png_bytes(color=(10, 20, 30)), "png")
    b = store.save(png_bytes(color=(30, 20, 10)), "png")
    assert a != b


def test_store_rejects_empty(tmp_path) -> None:
    with pytest.raises(ValueError):
        ImageStore(tmp_path).save(b"", "png")


# ---------- 装饰图判定 ----------


def test_tiny_image_is_decorative() -> None:
    info = analyze_image(png_bytes(size=(16, 16)))
    assert info.is_decorative
    assert info.reason == "too_small"


def test_uniform_color_is_decorative() -> None:
    info = analyze_image(png_bytes(size=(200, 200), color=(250, 250, 250)))
    assert info.is_decorative
    # 纯色图压缩后可能小于字节阈值，两种原因都算"可跳过"
    assert info.reason in {"uniform_color", "few_bytes"}


def test_noisy_image_is_not_decorative() -> None:
    info = analyze_image(png_bytes(size=(200, 200), noise=True))
    assert not info.is_decorative


# ---------- 缓存与服务 ----------


class FakeVision:
    name = "fake-vision"

    def __init__(self, *, available: bool = True, delay: float = 0.0,
                 description: str = "流程图：申请 → 审批 → 退款", fail_times: int = 0) -> None:
        self.available = available
        self.delay = delay
        self.description = description
        self.fail_times = fail_times
        self.calls = 0

    def is_available(self) -> bool:
        return self.available

    def describe(self, data: bytes, suffix: str = "png") -> VisionResult:
        self.calls += 1
        if self.delay:
            time.sleep(self.delay)
        if self.fail_times > 0:
            self.fail_times -= 1
            raise VisionUnavailableError("boom")
        return VisionResult(description=self.description, model="fake-model")


def test_cache_persists_across_instances(tmp_path) -> None:
    path = tmp_path / "cache.json"
    cache = VisionCache(path)
    cache.put("abc123", "流程图描述", "fake-model")

    reloaded = VisionCache(path)
    entry = reloaded.get("abc123")

    assert entry is not None
    assert entry.description == "流程图描述"
    assert entry.model == "fake-model"


def test_service_uses_cache_and_counts(tmp_path) -> None:
    provider = FakeVision()
    cache = VisionCache(tmp_path / "c.json")
    data = png_bytes()

    with VisionService(provider, cache) as service:
        first = service.describe(data)
        second = service.describe(data)

    assert first is not None and second is not None
    assert provider.calls == 1
    assert service.stats.calls == 1
    assert service.stats.cache_hits == 1
    assert second.from_cache is True


def test_service_budget_blocks_extra_calls() -> None:
    provider = FakeVision()
    with VisionService(provider, None, max_calls_per_doc=1) as service:
        assert service.describe(png_bytes(color=(1, 2, 3))) is not None
        assert service.describe(png_bytes(color=(9, 8, 7))) is None

    assert service.stats.skipped_budget == 1
    assert provider.calls == 1


def test_service_timeout_returns_none() -> None:
    provider = FakeVision(delay=1.0)
    with VisionService(provider, None, timeout_s=0.2, retries=0) as service:
        assert service.describe(png_bytes()) is None
    assert service.stats.failures == 1


def test_service_unavailable_returns_none() -> None:
    provider = FakeVision(available=False)
    with VisionService(provider, None) as service:
        assert service.describe(png_bytes()) is None
    assert provider.calls == 0
    assert service.stats.failures == 1


# ---------- 解析 + 富化 ----------


def build_pdf_with_image(path, image_bytes: bytes) -> None:
    png = path.parent / "src.png"
    png.write_bytes(image_bytes)
    doc = pymupdf.open()
    page = doc.new_page(width=PAGE_W, height=PAGE_H)
    page.insert_text((72, 100), "Figure Section", fontsize=16)
    page.insert_image(pymupdf.Rect(80, 140, 300, 300), filename=str(png))
    doc.save(str(path))
    doc.close()


def test_parse_then_enrich_sets_description_without_touching_text(tmp_path) -> None:
    pdf = tmp_path / "fig.pdf"
    build_pdf_with_image(pdf, png_bytes(size=(200, 200), noise=True))

    store = ImageStore(tmp_path / "images")
    ir = parse_pdf_layout(pdf, "doc_fig", image_sink=store.sink())
    assert validate(ir, verify_image_files=True).ok

    provider = FakeVision()
    with VisionService(provider, VisionCache(tmp_path / "c.json")) as service:
        stats = enrich_ir_images(ir, service)

    assert stats["described"] == 1
    image_block = next(b for b in ir.blocks if b.block_type == "image")
    assert image_block.image is not None
    assert image_block.image.vision_description.startswith("流程图")
    assert image_block.image.vision_model == "fake-model"
    assert image_block.text == ""  # 派生内容不得写回原文


def test_enrich_skips_decorative_image(tmp_path) -> None:
    pdf = tmp_path / "flat.pdf"
    build_pdf_with_image(pdf, png_bytes(size=(200, 200), color=(255, 255, 255)))

    store = ImageStore(tmp_path / "images")
    ir = parse_pdf_layout(pdf, "doc_flat", image_sink=store.sink())

    provider = FakeVision()
    with VisionService(provider, None) as service:
        stats = enrich_ir_images(ir, service)

    assert stats["skipped_decorative"] == 1
    assert stats["described"] == 0
    assert provider.calls == 0
    image_block = next(b for b in ir.blocks if b.block_type == "image")
    assert image_block.image is not None and image_block.image.is_decorative is True


def test_enrich_without_service_records_failure(tmp_path) -> None:
    pdf = tmp_path / "x.pdf"
    build_pdf_with_image(pdf, png_bytes(size=(200, 200), noise=True))
    store = ImageStore(tmp_path / "images")
    ir = parse_pdf_layout(pdf, "doc_x", image_sink=store.sink())

    stats = enrich_ir_images(ir, None)

    assert stats["failed"] == 1
    assert stats["described"] == 0
