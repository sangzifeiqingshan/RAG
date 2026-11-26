"""OCR 服务与扫描页分流测试（用 Fake Provider，不加载真实模型）。"""

from __future__ import annotations

import time

import pymupdf
import pytest
from app.services.ingest.ir import validate
from app.services.ingest.ocr import OcrLine, OcrResult, OcrService, OcrUnavailableError
from app.services.ingest.pdf_layout import parse_pdf_layout

PAGE_W, PAGE_H = 595.0, 842.0


class FakeProvider:
    name = "fake-ocr"

    def __init__(self, lines=None, *, available: bool = True, delay: float = 0.0,
                 fail_times: int = 0) -> None:
        self.lines = lines or []
        self.available = available
        self.delay = delay
        self.fail_times = fail_times
        self.calls = 0

    def is_available(self) -> bool:
        return self.available

    def recognize(self, image: object) -> OcrResult:
        self.calls += 1
        if self.delay:
            time.sleep(self.delay)
        if self.fail_times > 0:
            self.fail_times -= 1
            raise RuntimeError("boom")
        confidence = (
            sum(line.confidence for line in self.lines) / len(self.lines) if self.lines else 0.0
        )
        return OcrResult(lines=list(self.lines), confidence=confidence, provider=self.name)


def make_scan_pdf(path) -> None:
    """只放图片、不放文字的 PDF，模拟扫描件。"""
    from PIL import Image

    png = path.parent / "scan.png"
    Image.new("RGB", (200, 120), (250, 250, 250)).save(png)

    doc = pymupdf.open()
    page = doc.new_page(width=PAGE_W, height=PAGE_H)
    page.insert_image(pymupdf.Rect(50, 100, 545, 500), filename=str(png))
    doc.save(str(path))
    doc.close()


def ocr_lines() -> list[OcrLine]:
    # bbox 用"渲染像素"坐标，service 会按 72/dpi 回缩到页面坐标
    return [
        # dpi=200 时 1pt=2.78px；下面按像素给坐标，回缩后仍落在 595×842 页面内
        OcrLine(text="报销标准 300 元", bbox=(200, 400, 1400, 500), confidence=0.92),
        OcrLine(text="部门经理 500 元", bbox=(200, 520, 1400, 620), confidence=0.88),
        OcrLine(text="模糊的一行", bbox=(200, 640, 900, 720), confidence=0.42),
    ]


# ---------- Service ----------


def test_service_returns_result_and_counts_calls() -> None:
    provider = FakeProvider(ocr_lines())
    with OcrService(provider, timeout_s=5) as service:
        result = service.recognize(b"img")
    assert result.provider == "fake-ocr"
    assert result.text.startswith("报销标准")
    assert provider.calls == 1


def test_service_timeout_raises() -> None:
    provider = FakeProvider(ocr_lines(), delay=1.0)
    with OcrService(provider, timeout_s=0.2, retries=0) as service:
        with pytest.raises(OcrUnavailableError, match="超时"):
            service.recognize(b"img")


def test_service_retries_once_then_succeeds() -> None:
    provider = FakeProvider(ocr_lines(), fail_times=1)
    with OcrService(provider, timeout_s=5, retries=1) as service:
        result = service.recognize(b"img")
    assert provider.calls == 2
    assert result.lines


def test_low_confidence_lines_detected() -> None:
    result = OcrResult(lines=ocr_lines(), confidence=0.7)
    assert len(result.low_confidence_lines()) == 1


# ---------- 解析分流 ----------


def test_scanned_page_without_ocr_records_warning(tmp_path) -> None:
    pdf = tmp_path / "scan.pdf"
    make_scan_pdf(pdf)

    ir = parse_pdf_layout(pdf, "doc_scan")

    assert ir.stats["scanned_pages_without_ocr"] == 1
    assert any("未启用 OCR" in item for item in ir.warnings)
    assert [b for b in ir.blocks if b.block_type == "paragraph"] == []
    assert validate(ir).ok


def test_scanned_page_with_ocr_produces_blocks(tmp_path) -> None:
    pdf = tmp_path / "scan2.pdf"
    make_scan_pdf(pdf)
    provider = FakeProvider(ocr_lines())

    with OcrService(provider, timeout_s=5) as service:
        ir = parse_pdf_layout(pdf, "doc_scan2", ocr_service=service)

    assert ir.stats["ocr_pages"] == 1
    assert ir.stats["ocr_low_confidence_lines"] == 1

    paragraphs = [b for b in ir.blocks if b.block_type == "paragraph"]
    assert paragraphs
    assert paragraphs[0].source_location["ocr"] is True
    assert paragraphs[0].page_no == 1
    assert paragraphs[0].bbox is not None
    assert validate(ir).ok


def test_ocr_unavailable_degrades_gracefully(tmp_path) -> None:
    pdf = tmp_path / "scan3.pdf"
    make_scan_pdf(pdf)
    provider = FakeProvider(ocr_lines(), available=False)

    with OcrService(provider) as service:
        ir = parse_pdf_layout(pdf, "doc_scan3", ocr_service=service)

    assert ir.stats["scanned_pages_without_ocr"] == 1
    assert any("OCR 引擎不可用" in item for item in ir.warnings)
    assert provider.calls == 0


def test_mixed_pdf_only_ocr_scanned_page(tmp_path) -> None:
    """第 1 页有文本层、第 2 页是图片：只对第 2 页 OCR。"""
    from PIL import Image

    png = tmp_path / "scan.png"
    Image.new("RGB", (200, 120), (240, 240, 240)).save(png)

    pdf = tmp_path / "mixed.pdf"
    doc = pymupdf.open()
    page1 = doc.new_page(width=PAGE_W, height=PAGE_H)
    page1.insert_text((72, 120), "Text Page", fontsize=18)
    page1.insert_text((72, 180), "Body content on page one.", fontsize=10)
    page2 = doc.new_page(width=PAGE_W, height=PAGE_H)
    page2.insert_image(pymupdf.Rect(50, 100, 545, 500), filename=str(png))
    doc.save(str(pdf))
    doc.close()

    provider = FakeProvider(ocr_lines())
    with OcrService(provider, timeout_s=5) as service:
        ir = parse_pdf_layout(pdf, "doc_mixed", ocr_service=service)

    assert ir.stats["ocr_pages"] == 1
    assert provider.calls == 1
    assert any(b.page_no == 1 and "Text Page" in b.text for b in ir.blocks)
    assert any(b.page_no == 2 and b.source_location.get("ocr") for b in ir.blocks)
    assert validate(ir).ok
