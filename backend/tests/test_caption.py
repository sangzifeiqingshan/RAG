"""多模态 Caption 编排单元测试。

设计已收敛：解析器只登记图片块，描述文本由 ingest 层的 ``enrich_images``
统一补齐。本文件全部离线——视觉模型调用被 monkeypatch 替换，不发起网络请求。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from app.schemas.document import ParsedBlock, ParseResult
from app.services.ingest import caption


def _stub(multimodal: bool = True, configured: bool = True) -> SimpleNamespace:
    return SimpleNamespace(
        llm=SimpleNamespace(multimodal_enabled=multimodal, configured=configured)
    )


def _image_result(count: int = 1) -> ParseResult:
    return ParseResult(
        blocks=[
            ParsedBlock(
                text="",
                page_no=index + 1,
                block_type="image",
                image_bytes=b"png-bytes",
                image_suffix="png",
            )
            for index in range(count)
        ]
    )


def _tiny_png(tmp_path: Path) -> Path:
    import base64

    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
    )
    path = tmp_path / "photo.png"
    path.write_bytes(png)
    return path


def test_data_url_encodes_suffix() -> None:
    uri = caption._data_url(b"abc", "jpg")
    assert uri.startswith("data:image/jpeg;base64,")


def test_enrich_images_fills_text_from_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(caption, "get_settings", lambda: _stub())
    monkeypatch.setattr(
        caption, "caption_bytes", lambda data, suffix, model=None: "柱状图：智能门锁收入最高"
    )

    result = caption.enrich_images(_image_result())

    assert result.blocks[0].text == "【图片描述】柱状图：智能门锁收入最高"
    assert not result.warnings


def test_enrich_images_reads_standalone_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(caption, "get_settings", lambda: _stub())
    monkeypatch.setattr(caption, "caption_bytes", lambda data, suffix, model=None: "一张产品截图")
    parsed = ParseResult(
        blocks=[
            ParsedBlock(text="", page_no=1, block_type="image", image_path=str(_tiny_png(tmp_path)))
        ]
    )

    result = caption.enrich_images(parsed)

    assert result.blocks[0].text == "【图片描述】一张产品截图"


def test_enrich_images_skips_when_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(caption, "get_settings", lambda: _stub(multimodal=False))
    monkeypatch.setattr(
        caption, "caption_bytes", lambda *args, **kwargs: pytest.fail("不应调用视觉模型")
    )

    result = caption.enrich_images(_image_result())

    assert result.blocks[0].text == ""
    assert any("多模态" in item for item in result.warnings)


def test_enrich_images_degrades_on_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(data, suffix, model=None):
        raise RuntimeError("upstream 500")

    monkeypatch.setattr(caption, "get_settings", lambda: _stub())
    monkeypatch.setattr(caption, "caption_bytes", boom)

    result = caption.enrich_images(_image_result())

    assert result.blocks[0].text == ""
    assert any("生成失败" in item for item in result.warnings)


def test_enrich_images_respects_max_images(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(caption, "get_settings", lambda: _stub())
    monkeypatch.setattr(caption, "caption_bytes", lambda data, suffix, model=None: "描述")

    result = caption.enrich_images(_image_result(count=3), max_images=1)

    assert result.blocks[0].text == "【图片描述】描述"
    assert result.blocks[1].text == ""
    assert any("超过" in item for item in result.warnings)


def test_enrich_images_noop_without_images(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        caption, "caption_bytes", lambda *args, **kwargs: pytest.fail("不应调用视觉模型")
    )
    parsed = ParseResult(blocks=[ParsedBlock(text="正文", page_no=1)])

    result = caption.enrich_images(parsed)

    assert result.blocks[0].text == "正文"
    assert not result.warnings
