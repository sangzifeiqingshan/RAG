"""B8c 预备测试：IR 落盘与阶段常量。"""

from __future__ import annotations

import json

import pytest
from app.services.ingest.ir import BBox, DocumentBlock, DocumentIR
from app.services.ingest.ir_store import IRStore
from app.services.ingest.stages import (
    FAILED_STAGE,
    STAGES,
    is_known_stage,
    label_of,
    next_stage,
    progress_percent,
    stage_index,
)


def make_ir(doc_id: str = "doc1") -> DocumentIR:
    return DocumentIR(
        document_id=doc_id,
        filename="a.pdf",
        file_type="pdf",
        page_count=2,
        parser_name="pdf_layout",
        parser_version="2.0.0",
        blocks=[
            DocumentBlock(
                block_id=f"{doc_id}:p1:h1",
                document_id=doc_id,
                page_no=1,
                block_type="title",
                text="第一章",
                bbox=BBox(10, 10, 100, 30, 595, 842),
            )
        ],
    )


# ---------- IR 落盘 ----------


def test_ir_store_roundtrip(tmp_path) -> None:
    store = IRStore(tmp_path / "ir")
    ir = make_ir()

    path = store.save(ir)
    assert path is not None and path.is_file()
    assert store.exists("doc1")

    loaded = store.load("doc1")
    assert loaded is not None
    assert loaded.document_id == "doc1"
    assert loaded.blocks[0].bbox is not None
    assert loaded.blocks[0].bbox.page_width == 595
    assert store.stats["saved"] == 1


def test_ir_store_skips_oversized_document(tmp_path) -> None:
    store = IRStore(tmp_path / "ir", max_bytes=10)
    result = store.save(make_ir())

    assert result is None
    assert store.stats["skipped_too_large"] == 1
    assert not store.exists("doc1")


def test_ir_store_missing_and_corrupt(tmp_path) -> None:
    store = IRStore(tmp_path / "ir")
    assert store.load("nope") is None

    target = store.path_for("bad")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("{not json", encoding="utf-8")
    assert store.load("bad") is None


def test_ir_store_list_and_delete(tmp_path) -> None:
    store = IRStore(tmp_path / "ir")
    store.save(make_ir("a"))
    store.save(make_ir("b"))

    assert store.list_documents() == ["a", "b"]
    assert store.list_documents(limit=1) == ["a"]
    assert store.delete("a") is True
    assert store.delete("a") is False
    assert store.list_documents() == ["b"]


def test_ir_store_sanitizes_document_id(tmp_path) -> None:
    store = IRStore(tmp_path / "ir")
    path = store.path_for("../../evil")
    assert ".." not in path.name
    assert path.parent == (tmp_path / "ir").resolve()


def test_ir_store_no_tmp_left_behind(tmp_path) -> None:
    store = IRStore(tmp_path / "ir")
    store.save(make_ir())

    leftovers = list((tmp_path / "ir").glob("*.tmp"))
    assert leftovers == []
    payload = json.loads(next((tmp_path / "ir").glob("*.json")).read_text(encoding="utf-8"))
    assert payload["document_id"] == "doc1"


# ---------- 阶段常量 ----------


def test_stage_sequence_and_progress_monotonic() -> None:
    percents = [progress_percent(stage) for stage in STAGES]
    assert percents == sorted(percents)
    assert percents[-1] == 100


def test_stage_helpers() -> None:
    assert stage_index("parsing") == 1
    assert next_stage("parsing") == "layout_analysis"
    assert next_stage("completed") is None
    assert next_stage(FAILED_STAGE) is None
    assert label_of("vision_understanding") == "图片理解"
    assert is_known_stage("ocr") and is_known_stage(FAILED_STAGE)
    assert not is_known_stage("magic")


def test_unknown_stage_rejected() -> None:
    with pytest.raises(ValueError, match="未知阶段"):
        stage_index("nope")
