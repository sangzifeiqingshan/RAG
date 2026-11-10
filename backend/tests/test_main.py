"""应用入口冒烟测试。"""

from __future__ import annotations

from app.main import app
from fastapi.testclient import TestClient


def test_healthz_returns_spec_summary() -> None:
    with TestClient(app) as client:
        response = client.get("/healthz")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["task_id"] == "xinglan_rag_v1"
    assert body["generator_model"] == "qwen-max"
    assert body["retriever_mode"] == "hybrid"
    assert body["collection"] == "kb_chunks_v1"
