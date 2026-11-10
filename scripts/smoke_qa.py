"""问答链路冒烟：走真实 HTTP + SSE，打印逐字输出、引用与耗时。

用法：
    uv run python -m scripts.smoke_qa --q "混合检索是怎么做的"
    uv run python -m scripts.smoke_qa --q "..." --kb kb_hr_policy --base http://127.0.0.1:8000
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import httpx  # noqa: E402
from app.core.db import SessionLocal  # noqa: E402
from app.core.security import create_access_token, hash_password  # noqa: E402
from app.models.user import User  # noqa: E402
from sqlalchemy import select  # noqa: E402

DEMO_USER = "demo"
DEMO_PASSWORD = "Passw0rd123"


def ensure_demo_user() -> tuple[int, str]:
    with SessionLocal() as session:
        user = session.scalar(select(User).where(User.username == DEMO_USER))
        if user is None:
            user = User(
                username=DEMO_USER,
                password_hash=hash_password(DEMO_PASSWORD),
                nickname="演示账号",
            )
            session.add(user)
            session.commit()
            session.refresh(user)
        return user.id, user.username


def parse_sse(line: str) -> tuple[str, dict] | None:
    if not line.startswith("data: "):
        return None
    try:
        return "data", json.loads(line[6:])
    except json.JSONDecodeError:
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description="问答链路冒烟")
    parser.add_argument("--q", required=True, help="问题")
    parser.add_argument("--kb", default="kb_hr_policy")
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--timeout", type=float, default=60.0)
    args = parser.parse_args()

    user_id, username = ensure_demo_user()
    token = create_access_token(user_id, username)

    payload = {
        "query": args.q,
        "kb_ids": [args.kb],
        "history": [],
        "history_turns": 5,
    }

    started = time.perf_counter()
    first_token_at: float | None = None
    answer_parts: list[str] = []
    event_name = ""
    citations: list[dict] = []
    meta: dict = {}
    done: dict = {}

    print(f"问题：{args.q}\n")
    with httpx.Client(timeout=args.timeout, trust_env=False) as client:
        with client.stream(
            "POST",
            f"{args.base}/api/v1/chat/stream",
            json=payload,
            headers={"Authorization": f"Bearer {token}"},
        ) as response:
            if response.status_code != 200:
                response.read()
                print(f"HTTP {response.status_code}: {response.text[:300]}")
                return 1

            for raw in response.iter_lines():
                if raw.startswith("event: "):
                    event_name = raw[7:].strip()
                    continue
                parsed = parse_sse(raw)
                if parsed is None:
                    continue
                _, data = parsed

                if event_name == "meta":
                    meta = data
                elif event_name == "token":
                    delta = data.get("delta", "")
                    if delta and first_token_at is None:
                        first_token_at = time.perf_counter() - started
                    answer_parts.append(delta)
                    print(delta, end="", flush=True)
                elif event_name == "citation":
                    citations = data.get("items", [])
                elif event_name == "done":
                    done = data
                elif event_name == "error":
                    print(f"\n[错误] {data.get('message')}")

    total = time.perf_counter() - started
    print("\n")
    print("-" * 68)
    print(f"意图          : {meta.get('intent')}")
    print(f"重写后问题    : {meta.get('rewritten_query')}")
    print(f"命中父块      : {meta.get('context_count')}  检索耗时 {meta.get('retrieval_ms')}ms")
    print(f"重排 top1     : {meta.get('rerank_top1')}")
    print(f"降级通道      : {meta.get('degraded') or '无'}")
    print(f"拒答          : {meta.get('refused')} {meta.get('refuse_reason') or ''}")
    print(f"首 token      : {first_token_at:.2f}s" if first_token_at else "首 token      : -")
    print(f"总耗时        : {total:.2f}s")
    print(f"引用条数      : {len(citations)}  覆盖率 {done.get('coverage')}")
    for item in citations:
        print(
            f"  [{item['index']}] {item['doc_id']} p{item['page_no']} "
            f"score={item['score']} | {item['quote'][:40]}..."
        )
    print("-" * 68)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
