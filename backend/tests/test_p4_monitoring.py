"""P4 测试：失败分类 / 反馈导出 / 监控字段。"""

from __future__ import annotations

import json

import pytest
from app.core.db import Base
from app.models.conversation import Message
from app.models.user import User
from app.services.ingest.evaluation.failure_taxonomy import classify_failure, summarize_failures
from app.services.ingest.evaluation.feedback_export import export_to_file
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

# ---------- 失败分类 ----------


def test_recall_miss_when_answerable_refused() -> None:
    row = {"answerable": True, "refused": True, "answerability": "no_evidence"}
    assert classify_failure(row) == "recall_miss"


def test_none_for_correct_refusal() -> None:
    row = {"answerable": False, "refused": True}
    assert classify_failure(row) == "none"


def test_permission_when_invisible_doc_answered() -> None:
    row = {"answerable": False, "refused": False}
    assert classify_failure(row) == "permission"


def test_rerank_when_hit_but_not_in_topk() -> None:
    row = {"answerable": True, "refused": False, "hit_rate": 1,
           "answerability": "ok", "judge_correctness": {"score": 0.9}}
    assert classify_failure(row) == "none"

    row = {"answerable": True, "refused": False, "hit_rate": 1,
           "answerability": "ok", "recall_at_5": 0,
           "judge_correctness": {"score": 0.1}}
    # hit_rate=1 但 recall@5=0 → 证据在召回池里但被挤出 top-K → rerank
    assert classify_failure(row) == "rerank"


def test_insufficient_context_for_weak_evidence() -> None:
    row = {"answerable": True, "refused": False, "hit_rate": 1,
           "answerability": "weak_evidence", "judge_correctness": {"score": 0.3}}
    assert classify_failure(row) == "insufficient_context"


def test_generation_when_evidence_ok_but_wrong() -> None:
    row = {"answerable": True, "refused": False, "hit_rate": 1,
           "answerability": "ok", "judge_correctness": {"score": 0.2}}
    assert classify_failure(row) == "generation"


def test_citation_when_correct_but_unsupported() -> None:
    row = {"answerable": True, "refused": False, "hit_rate": 1,
           "answerability": "ok", "judge_correctness": {"score": 0.9},
           "citation_support": {"support_rate": 0.5}}
    assert classify_failure(row) == "citation"


def test_version_when_expected_version_mismatch() -> None:
    row = {"answerable": True, "refused": False, "hit_rate": 1,
           "answerability": "ok", "expected_version_ok": False}
    assert classify_failure(row) == "version"


def test_summarize_orders_by_count() -> None:
    rows = [
        {"answerable": True, "refused": True, "answerability": "no_evidence"},
        {"answerable": True, "refused": True, "answerability": "no_evidence"},
        {"answerable": False, "refused": False},
    ]
    summary = summarize_failures(rows)
    assert summary["recall_miss"] == 2
    assert summary["permission"] == 1


# ---------- 反馈回流导出 ----------


@pytest.fixture()
def like_session():
    engine = create_engine(
        "sqlite://", future=True, connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    session = factory()
    user = User(username="fb", password_hash="x", is_active=True)
    session.add(user)
    session.commit()
    session.add(
        Message(session_id="s1", role="user", content="主管报销上限？")
    )
    session.add(
        Message(session_id="s1", role="user", content="主管报销上限？")
    )
    session.add(
        Message(
            session_id="s1", role="assistant", content="主管的报销上限是150元。",
            feedback=-1,
        )
    )
    session.commit()
    yield session
    session.close()


def test_export_negative_feedback_pending(like_session, tmp_path) -> None:
    result = export_to_file(like_session, tmp_path / "feedback.json")

    assert result["exported"] == 1
    data = json.loads((tmp_path / "feedback.json").read_text(encoding="utf-8"))
    row = data["rows"][0]
    assert row["question"] == "主管报销上限？"
    assert row["review_status"] == "pending", "未审核反馈不得直接当正确答案"
    assert row["feedback"] == "dislike"
    assert data["review_note"]
