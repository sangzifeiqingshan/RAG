"""B8c 收尾测试：流水线 + 落库 + 版本激活（SQLite，无需 MySQL）。"""

from __future__ import annotations

import pytest
from app.core.db import Base
from app.models.parsing import DocumentBlockRow, DocumentParseStateRow
from app.services.ingest.ir_store import IRStore
from app.services.ingest.persist import load_active_version, load_artifacts
from app.services.ingest.pipeline_db import ingest_and_persist
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker


class FakeEmbedder:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, texts: list[str]) -> list[dict]:
        self.calls += 1
        return [{"dense": [0.1, 0.2], "sparse": {"3": 0.4}} for _ in texts]


class FakeIndexer:
    def __init__(self, *, return_count: int | None = None) -> None:
        self.return_count = return_count
        self.calls: list[dict] = []

    def upsert_chunks(self, chunks, vectors, **kwargs) -> int:  # noqa: ANN001
        self.calls.append({"count": len(chunks), **kwargs})
        return self.return_count if self.return_count is not None else len(chunks)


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


def test_first_ingest_persists_and_activates(tmp_path, session: Session) -> None:
    docx = tmp_path / "a.docx"
    build_docx(docx)
    store = IRStore(tmp_path / "ir")

    result, artifacts = ingest_and_persist(
        session,
        docx,
        "doc_a",
        embedder=FakeEmbedder(),
        indexer=FakeIndexer(),
        kb_id="kb1",
        ir_store=store,
    )

    assert result.ok, result.warnings
    assert artifacts["blocks"] > 0
    assert artifacts["tables"] == 1
    assert load_active_version(session, "doc_a") == 1
    assert store.exists("doc_a")

    payload = load_artifacts(session, "doc_a")
    assert payload["version"] == 1
    assert payload["tables"][0]["rows"] == [["员工", "300元"]]

    state = session.get(DocumentParseStateRow, "doc_a")
    assert state is not None and state.parser_name == "docx_layout"
    assert state.chunk_strategy_version == "v2"


def test_second_ingest_creates_new_version_and_keeps_old(tmp_path, session: Session) -> None:
    docx = tmp_path / "b.docx"
    build_docx(docx)

    first, _ = ingest_and_persist(
        session, docx, "doc_b", embedder=FakeEmbedder(), indexer=FakeIndexer(), kb_id="kb1"
    )
    second, _ = ingest_and_persist(
        session, docx, "doc_b", embedder=FakeEmbedder(), indexer=FakeIndexer(), kb_id="kb1"
    )

    assert first.plan.to_version == 1
    assert second.plan.to_version == 2
    assert load_active_version(session, "doc_b") == 2

    total = session.scalar(select(func.count()).select_from(DocumentBlockRow))
    per_version = session.scalar(
        select(func.count()).select_from(DocumentBlockRow).where(DocumentBlockRow.version == 1)
    )
    assert per_version > 0
    assert total == per_version * 2  # 两个版本共存


def test_dry_run_persists_nothing(tmp_path, session: Session) -> None:
    docx = tmp_path / "c.docx"
    build_docx(docx)
    store = IRStore(tmp_path / "ir")

    result, artifacts = ingest_and_persist(
        session,
        docx,
        "doc_c",
        embedder=FakeEmbedder(),
        indexer=FakeIndexer(),
        kb_id="kb1",
        ir_store=store,
        dry_run=True,
    )

    assert result.chunks
    assert artifacts == {}
    assert load_active_version(session, "doc_c") is None
    assert not store.exists("doc_c")


def test_short_write_blocks_activation(tmp_path, session: Session) -> None:
    docx = tmp_path / "d.docx"
    build_docx(docx)

    result, artifacts = ingest_and_persist(
        session,
        docx,
        "doc_d",
        embedder=FakeEmbedder(),
        indexer=FakeIndexer(return_count=1),
        kb_id="kb1",
    )

    assert not result.ok
    assert artifacts == {}
    assert load_active_version(session, "doc_d") is None
    assert session.scalar(select(func.count()).select_from(DocumentBlockRow)) == 0


def test_explicit_current_version_is_respected(tmp_path, session: Session) -> None:
    docx = tmp_path / "e.docx"
    build_docx(docx)

    result, _ = ingest_and_persist(
        session,
        docx,
        "doc_e",
        embedder=FakeEmbedder(),
        indexer=FakeIndexer(),
        kb_id="kb1",
        current_version=5,
    )

    assert result.plan.to_version == 6
    assert load_active_version(session, "doc_e") == 6


class CleanupIndexer(FakeIndexer):
    def __init__(self) -> None:
        super().__init__()
        self.cleanups: list[tuple[str, int]] = []

    def delete_older_versions(self, doc_id: str, keep_version: int) -> int:
        self.cleanups.append((doc_id, keep_version))
        return 4


def test_retire_older_versions_calls_indexer() -> None:
    from app.services.ingest.pipeline_db import retire_older_versions

    indexer = CleanupIndexer()
    deleted = retire_older_versions(indexer, "doc1", keep_version=3)

    assert deleted == 4
    assert indexer.cleanups == [("doc1", 3)]


def test_retire_older_versions_dry_run_does_nothing() -> None:
    from app.services.ingest.pipeline_db import retire_older_versions

    indexer = CleanupIndexer()
    assert retire_older_versions(indexer, "doc1", keep_version=2, dry_run=True) == 0
    assert indexer.cleanups == []


def test_retire_older_versions_tolerates_missing_support() -> None:
    from app.services.ingest.pipeline_db import retire_older_versions

    assert retire_older_versions(FakeIndexer(), "doc1", keep_version=2) == 0


# ---------- 子块镜像 ----------


def _mirror_rows(session):
    from app.models.kb import DocumentChunk
    from sqlalchemy import select

    return session.scalars(select(DocumentChunk).order_by(DocumentChunk.ordinal)).all()


def test_ingest_mirrors_child_chunks(tmp_path, session) -> None:
    docx = tmp_path / "m.docx"
    build_docx(docx)

    result, artifacts = ingest_and_persist(
        session, docx, "doc_m", embedder=FakeEmbedder(), indexer=FakeIndexer(), kb_id="kb1"
    )

    children = [c for c in result.chunks if c.chunk_type == "child"]
    rows = _mirror_rows(session)

    assert artifacts["chunks"] == len(children)
    assert len(rows) == len(children)
    assert [row.ordinal for row in rows] == list(range(len(children)))
    assert rows[0].chunk_id == children[0].chunk_id
    assert all(row.content_hash for row in rows)
    assert all(row.deleted is False for row in rows)


def test_mirror_replaces_previous_rows(tmp_path, session) -> None:
    docx = tmp_path / "n.docx"
    build_docx(docx)

    ingest_and_persist(session, docx, "doc_n", embedder=FakeEmbedder(), indexer=FakeIndexer(), kb_id="kb1")
    first = len(_mirror_rows(session))
    ingest_and_persist(session, docx, "doc_n", embedder=FakeEmbedder(), indexer=FakeIndexer(), kb_id="kb1")

    assert first > 0
    assert len(_mirror_rows(session)) == first  # 覆盖而非累加


def test_mirror_respects_tombstones(tmp_path, session) -> None:

    docx = tmp_path / "o.docx"
    build_docx(docx)

    # 先跑一次拿到真实 chunk_id / hash，再把其中一条标成墓碑
    result, _ = ingest_and_persist(
        session, docx, "doc_o", embedder=FakeEmbedder(), indexer=FakeIndexer(), kb_id="kb1"
    )
    rows = _mirror_rows(session)
    victim = rows[0]
    victim.deleted = True
    session.commit()
    kept_hash = victim.content_hash
    kept_id = victim.chunk_id
    total_before = len(rows)

    ingest_and_persist(session, docx, "doc_o", embedder=FakeEmbedder(), indexer=FakeIndexer(), kb_id="kb1")

    rows_after = _mirror_rows(session)
    deleted_rows = [row for row in rows_after if row.deleted]
    alive_rows = [row for row in rows_after if not row.deleted]

    assert len(deleted_rows) == 1  # 墓碑保留
    assert deleted_rows[0].chunk_id == kept_id
    assert all(row.content_hash != kept_hash for row in alive_rows)  # 未复活
    assert len(alive_rows) == total_before - 1


def test_mirror_can_be_disabled(tmp_path, session) -> None:
    from app.models.kb import DocumentChunk
    from sqlalchemy import func, select

    docx = tmp_path / "p.docx"
    build_docx(docx)

    _, artifacts = ingest_and_persist(
        session,
        docx,
        "doc_p",
        embedder=FakeEmbedder(),
        indexer=FakeIndexer(),
        kb_id="kb1",
        mirror_chunks=False,
    )

    assert "chunks" not in artifacts
    assert session.scalar(select(func.count()).select_from(DocumentChunk)) == 0
