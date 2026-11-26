"""B8b 测试：入库流水线编排（依赖全部注入，不需要数据库）。"""

from __future__ import annotations

import io
import random

import pymupdf
import pytest
from app.services.ingest.images.store import ImageStore
from app.services.ingest.ir import validate
from app.services.ingest.pipeline import run_ingest
from app.services.ingest.vision import VisionResult, VisionService


class FakeEmbedder:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, texts: list[str]) -> list[dict]:
        self.calls.append(list(texts))
        return [{"dense": [0.1, 0.2, 0.3], "sparse": {"7": 0.5}} for _ in texts]


class FakeIndexer:
    def __init__(self, *, return_count: int | None = None) -> None:
        self.calls: list[dict] = []
        self.return_count = return_count

    def upsert_chunks(self, chunks, vectors, **kwargs) -> int:  # noqa: ANN001
        self.calls.append({"chunks": list(chunks), "vectors": list(vectors), **kwargs})
        return self.return_count if self.return_count is not None else len(chunks)


class FakeVision:
    name = "fake"

    def __init__(self, description: str = "三步审批流程图：申请 → 审批 → 退款") -> None:
        self.description = description
        self.calls = 0

    def is_available(self) -> bool:
        return True

    def describe(self, data: bytes, suffix: str = "png") -> VisionResult:
        self.calls += 1
        return VisionResult(description=self.description, model="fake-vl")


def build_docx(path) -> None:
    from docx import Document

    doc = Document()
    doc.add_heading("差旅管理制度", level=1)
    doc.add_paragraph("本制度适用于全体员工。")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "职级"
    table.cell(0, 1).text = "标准"
    table.cell(1, 0).text = "员工"
    table.cell(1, 1).text = "300元"
    doc.save(str(path))


def noisy_png(size=(200, 200)) -> bytes:
    from PIL import Image

    image = Image.new("RGB", size)
    rnd = random.Random(7)
    image.putdata([(rnd.randrange(256), rnd.randrange(256), rnd.randrange(256))
                   for _ in range(size[0] * size[1])])
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def test_pipeline_writes_chunks_with_extras_and_version(tmp_path) -> None:
    docx = tmp_path / "a.docx"
    build_docx(docx)

    embedder = FakeEmbedder()
    indexer = FakeIndexer()
    result = run_ingest(
        docx,
        "doc_a",
        embedder=embedder,
        indexer=indexer,
        kb_id="kb1",
        current_version=None,
    )

    assert result.ok, result.warnings
    assert result.written == len(result.chunks)
    assert result.plan.to_version == 1
    assert result.activation is not None and result.activation.ok

    call = indexer.calls[0]
    assert call["version"] == 1
    assert call["kb_id"] == "kb1"
    assert len(call["content_hashes"]) == len(result.chunks)
    assert all(item["block_type"] for item in call["extras"])
    assert all(item["parser_version"] == "2.0.0" for item in call["extras"])
    assert embedder.calls and len(embedder.calls[0]) == len(result.chunks)


def test_pipeline_increments_version(tmp_path) -> None:
    docx = tmp_path / "b.docx"
    build_docx(docx)

    result = run_ingest(
        docx, "doc_b", embedder=FakeEmbedder(), indexer=FakeIndexer(), kb_id="kb1", current_version=3
    )
    assert result.plan.to_version == 4


def test_dry_run_does_not_call_indexer(tmp_path) -> None:
    docx = tmp_path / "c.docx"
    build_docx(docx)
    indexer = FakeIndexer()

    result = run_ingest(
        docx,
        "doc_c",
        embedder=FakeEmbedder(),
        indexer=indexer,
        kb_id="kb1",
        dry_run=True,
    )

    assert result.chunks
    assert result.written == 0
    assert indexer.calls == []
    assert result.stats["dry_run"] is True


def test_embedder_count_mismatch_raises(tmp_path) -> None:
    docx = tmp_path / "d.docx"
    build_docx(docx)

    with pytest.raises(ValueError, match="向量数"):
        run_ingest(
            docx,
            "doc_d",
            embedder=lambda texts: [{"dense": [0.1], "sparse": {}}],
            indexer=FakeIndexer(),
            kb_id="kb1",
        )


def test_activation_fails_when_indexer_writes_less(tmp_path) -> None:
    docx = tmp_path / "e.docx"
    build_docx(docx)

    result = run_ingest(
        docx,
        "doc_e",
        embedder=FakeEmbedder(),
        indexer=FakeIndexer(return_count=1),
        kb_id="kb1",
    )

    assert result.activation is not None and not result.activation.ok
    assert any("激活校验未通过" in item for item in result.warnings)
    assert not result.ok


def test_table_chunks_carry_table_id_and_header(tmp_path) -> None:
    docx = tmp_path / "f.docx"
    build_docx(docx)

    result = run_ingest(docx, "doc_f", embedder=FakeEmbedder(), indexer=FakeIndexer(), kb_id="kb1")
    table_chunks = [c for c in result.chunks if c.block_type == "table"]
    extras = [item for item in FakeIndexer().calls]  # noqa: F841 - 仅为可读性

    assert table_chunks
    assert all(c.table_id for c in table_chunks)
    assert any("表头：" in c.text for c in table_chunks)


def test_pipeline_with_image_store_and_vision(tmp_path) -> None:
    pdf = tmp_path / "g.pdf"
    png = tmp_path / "n.png"
    png.write_bytes(noisy_png())
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 100), "Figure Block", fontsize=16)
    page.insert_image(pymupdf.Rect(80, 140, 300, 300), filename=str(png))
    doc.save(str(pdf))
    doc.close()

    store = ImageStore(tmp_path / "images")
    vision = FakeVision()
    with VisionService(vision, None) as service:
        result = run_ingest(
            pdf,
            "doc_g",
            embedder=FakeEmbedder(),
            indexer=FakeIndexer(),
            kb_id="kb1",
            image_store=store,
            vision_service=service,
        )

    assert result.ok, result.warnings
    image_chunks = [c for c in result.chunks if c.block_type == "image"]
    assert image_chunks
    assert any("三步审批流程图" in c.text for c in image_chunks)
    assert vision.calls == 1
    assert result.ir.stats["vision"]["described"] == 1


def test_markdown_goes_through_legacy_and_still_ingests(tmp_path) -> None:
    md = tmp_path / "h.md"
    md.write_text("# 标题\n\n正文内容足够长，用于验证 legacy 解析也能入库。", encoding="utf-8")

    result = run_ingest(md, "doc_h", embedder=FakeEmbedder(), indexer=FakeIndexer(), kb_id="kb1")

    assert result.chunks
    assert result.ir.parser_name == "legacy_parsers"
    assert result.stats["parser"].startswith("legacy_parsers")


def test_ir_from_pipeline_is_valid(tmp_path) -> None:
    docx = tmp_path / "i.docx"
    build_docx(docx)
    result = run_ingest(docx, "doc_i", embedder=FakeEmbedder(), indexer=FakeIndexer(), kb_id="kb1")

    assert validate(result.ir).ok
