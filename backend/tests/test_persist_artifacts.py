"""B8c 测试：解析产物落库与版本状态（用 SQLite 内存库，不需要 MySQL）。"""

from __future__ import annotations

import json

import pytest
from app.core.db import Base
from app.models.parsing import (
    DocumentBlockRow,
    DocumentImageRow,
    DocumentParseStateRow,
    DocumentTableRow,
)
from app.services.ingest.ir import (
    BBox,
    DocumentBlock,
    DocumentIR,
    ImageBlock,
    TableBlock,
    TableCell,
)
from app.services.ingest.persist import (
    activate_version,
    load_active_version,
    load_artifacts,
    save_parse_artifacts,
)
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker


@pytest.fixture()
def session() -> Session:
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    db = factory()
    try:
        yield db
    finally:
        db.close()


def make_ir(doc_id: str = "doc1") -> DocumentIR:
    table = TableBlock(
        table_id=f"{doc_id}:p1:t1",
        page_no=1,
        caption="住宿标准",
        headers=[["职级", "标准"]],
        rows=[["员工", "300元"]],
        cells=[TableCell(0, 0, "员工"), TableCell(0, 1, "300元")],
        merged_cells=[{"row": 0, "col": 0, "row_span": 1, "col_span": 2}],
        structure_confidence=0.9,
    )
    image = ImageBlock(
        image_id=f"{doc_id}:p1:i1",
        image_path="data/images/aa/x.png",
        image_hash="abc123",
        page_no=1,
        vision_description="三步审批流程图",
        vision_model="qwen3-vl-plus",
        ocr_text="申请 审批",
        ocr_confidence=0.81,
    )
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
                text="差旅制度",
                section_path=[],
                reading_order=1,
                bbox=BBox(10, 10, 200, 30, 595, 842),
            ),
            DocumentBlock(
                block_id=f"{doc_id}:p1:t1",
                document_id=doc_id,
                page_no=1,
                block_type="table",
                text="职级 | 标准",
                section_path=["差旅制度"],
                reading_order=2,
                bbox=BBox(10, 40, 300, 120, 595, 842),
                metadata={"table": table},
            ),
            DocumentBlock(
                block_id=f"{doc_id}:p1:i1",
                document_id=doc_id,
                page_no=1,
                block_type="image",
                text="",
                section_path=["差旅制度"],
                reading_order=3,
                metadata={"image": image},
            ),
        ],
    )


def test_save_artifacts_writes_blocks_tables_images(session: Session) -> None:
    ir = make_ir()
    counts = save_parse_artifacts(session, ir, version=1)
    session.commit()

    assert counts == {"blocks": 3, "tables": 1, "images": 1}
    assert len(session.scalars(select(DocumentBlockRow)).all()) == 3
    assert len(session.scalars(select(DocumentTableRow)).all()) == 1

    table_row = session.scalars(select(DocumentTableRow)).one()
    assert json.loads(table_row.rows_json) == [["员工", "300元"]]
    assert json.loads(table_row.merged_json)[0]["col_span"] == 2

    image_row = session.scalars(select(DocumentImageRow)).one()
    assert image_row.vision_model == "qwen3-vl-plus"
    assert image_row.ocr_confidence == pytest.approx(0.81)


def test_save_is_idempotent_per_version(session: Session) -> None:
    ir = make_ir()
    save_parse_artifacts(session, ir, version=1)
    save_parse_artifacts(session, ir, version=1)  # 同版本重跑
    session.commit()

    assert len(session.scalars(select(DocumentBlockRow)).all()) == 3


def test_new_version_coexists_with_old(session: Session) -> None:
    ir = make_ir()
    save_parse_artifacts(session, ir, version=1)
    save_parse_artifacts(session, ir, version=2)
    session.commit()

    rows = session.scalars(select(DocumentBlockRow)).all()
    assert len(rows) == 6  # 两个版本各 3 条，互不覆盖


def test_activate_and_load_active_version(session: Session) -> None:
    ir = make_ir()
    save_parse_artifacts(session, ir, version=1)
    save_parse_artifacts(session, ir, version=2)

    assert load_active_version(session, "doc1") is None
    state = activate_version(session, "doc1", 2, parser_name="pdf_layout", parser_version="2.0.0")
    session.commit()

    assert state.active_version == 2
    assert load_active_version(session, "doc1") == 2
    assert session.get(DocumentParseStateRow, "doc1").parser_name == "pdf_layout"


def test_load_artifacts_uses_active_version(session: Session) -> None:
    ir = make_ir()
    save_parse_artifacts(session, ir, version=1)
    save_parse_artifacts(session, ir, version=2)
    activate_version(session, "doc1", 2)
    session.commit()

    payload = load_artifacts(session, "doc1")

    assert payload["version"] == 2
    assert len(payload["blocks"]) == 3
    assert payload["blocks"][0]["section_path"] == []
    assert payload["tables"][0]["headers"] == [["职级", "标准"]]
    assert payload["images"][0]["vision_description"] == "三步审批流程图"


def test_load_artifacts_returns_empty_when_no_state(session: Session) -> None:
    payload = load_artifacts(session, "ghost")
    assert payload == {"version": None, "blocks": [], "tables": [], "images": []}
