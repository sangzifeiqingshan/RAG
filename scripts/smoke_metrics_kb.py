"""冒烟：验证按知识库拆分的指标接口，顺带打几条真实问答进去。"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import httpx
from sqlalchemy import select

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.db import open_session  # noqa: E402
from app.core.security import create_access_token  # noqa: E402
from app.models.user import User  # noqa: E402

BASE = "http://127.0.0.1:8000/api/v1"
KB_ID = "kb_2d273784d4"

QUESTIONS = [
    "工资几号发",
    "年假怎么申请",
    "报销流程是什么",
]


def token_for(username: str = "lcl") -> tuple[int, str]:
    with open_session() as db:
        user = db.scalar(select(User).where(User.username == username))
        if user is None:
            raise SystemExit(f"找不到用户 {username}")
        return user.id, create_access_token(user.id, user.username)


def ask(client: httpx.Client, headers: dict, question: str) -> dict:
    """走一次 SSE，取最后一帧的 meta。"""
    meta: dict = {}
    started = time.perf_counter()
    with client.stream(
        "POST", f"{BASE}/chat/stream", json={"query": question, "kb_ids": [KB_ID]}, headers=headers
    ) as resp:
        resp.raise_for_status()
        event = ""
        for line in resp.iter_lines():
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:") and event == "meta":
                meta = json.loads(line[5:].strip())
    meta["elapsed"] = round((time.perf_counter() - started) * 1000)
    return meta


def main() -> None:
    user_id, token = token_for()
    headers = {"Authorization": f"Bearer {token}"}
    print(f"用户 {user_id} token 已签发")

    with httpx.Client(timeout=120.0, trust_env=False) as client:
        for question in QUESTIONS:
            meta = ask(client, headers, question)
            print(f"  问「{question}」 -> from={meta.get('answer_from')} {meta.get('elapsed')}ms")

        summary = client.get(f"{BASE}/metrics/summary?days=7", headers=headers).json()
        print(
            f"\n汇总 total={summary['total']} fast={summary['fast_hits']} "
            f"refused={summary['refused']} coverage={summary['avg_coverage']}"
        )
        print("候选补问答对：", [row["question"] for row in summary["faq_candidates"][:3]])

        rows = client.get(f"{BASE}/metrics/kbs?days=7", headers=headers).json()
        print(f"\n按知识库（{len(rows)} 行）：")
        for row in rows:
            print(
                f"  {row['kb_name'][:18]:<20} total={row['total']:<3} "
                f"faq={row['faq_hits']:<3} rag={row['rag_hits']:<3} "
                f"refused={row['refused']:<3} cov={row['avg_coverage']:.2f} "
                f"p95={row['latency']['p95']}ms"
            )


if __name__ == "__main__":
    main()
