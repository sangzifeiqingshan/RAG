"""探针：拆解一次 RAG 问答的耗时结构（检索 / 首 token / 生成）。"""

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
    "试用期多长",
    "婚假有几天",
    "出差住宿一晚能报多少",
    "绩效不合格会怎样",
    "年假和病假分别怎么算",
    "报销要准备什么材料",
]


def token() -> str:
    with open_session() as db:
        user = db.scalar(select(User).where(User.username == "lcl"))
        return create_access_token(user.id, user.username)


def probe(client: httpx.Client, headers: dict, question: str, model: str | None) -> dict:
    body: dict = {"query": question, "kb_ids": [KB_ID]}
    if model:
        body["model"] = model

    started = time.perf_counter()
    marks: dict[str, float] = {}
    answer: list[str] = []
    meta: dict = {}
    chars_at_first = 0

    with client.stream("POST", f"{BASE}/chat/stream", json=body, headers=headers) as resp:
        resp.raise_for_status()
        event = ""
        for line in resp.iter_lines():
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                payload = json.loads(line[5:].strip())
                now = (time.perf_counter() - started) * 1000
                if event == "meta":
                    meta = payload
                    marks.setdefault("meta", now)
                elif event == "token":
                    if "first" not in marks:
                        marks["first"] = now
                        chars_at_first = len(payload.get("delta", ""))
                    answer.append(payload.get("delta", ""))
                elif event == "done":
                    marks["done"] = now

    text = "".join(answer)
    return {
        "q": question,
        "model": model or "default",
        "meta_ms": round(marks.get("meta", 0)),
        "ttft_ms": round(marks.get("first", 0)),
        "done_ms": round(marks.get("done", 0)),
        "chars": len(text),
        "first_chunk_chars": chars_at_first,
        "ctx": meta.get("context_count"),
        "from": meta.get("answer_from", "rag"),
    }


def main() -> None:
    # 支持命令行传问句，便于绕开语义缓存（同一问法第二次会命中缓存）
    questions = sys.argv[1:] or QUESTIONS
    headers = {"Authorization": f"Bearer {token()}"}
    rows: list[dict] = []
    with httpx.Client(timeout=180.0, trust_env=False) as client:
        for question in questions:
            row = probe(client, headers, question, None)
            rows.append(row)
            print(
                f"{row['q'][:14]:<16} meta={row['meta_ms']:>5}ms ttft={row['ttft_ms']:>6}ms "
                f"done={row['done_ms']:>6}ms 生成={row['done_ms'] - row['ttft_ms']:>6}ms "
                f"ctx={row['ctx']} chars={row['chars']} from={row['from']}"
            )

    rag = [row for row in rows if row["from"] == "rag"]
    if rag:
        ttft = sorted(row["ttft_ms"] for row in rag)
        done = sorted(row["done_ms"] for row in rag)
        mid = len(rag) // 2
        print(
            f"\nRAG {len(rag)} 条：TTFT 中位 {ttft[mid]}ms / 最大 {ttft[-1]}ms；"
            f"总耗时中位 {done[mid]}ms / 最大 {done[-1]}ms"
        )


if __name__ == "__main__":
    main()
