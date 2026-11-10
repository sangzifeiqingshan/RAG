"""动作 4 验收：端到端问答评测（延迟 / 引用 / 拒答）。

覆盖三类问题：
  IN   域内可答  —— 应给出带引用回答
  NEG  域外不可答 —— 应拒答或标注未溯源
  CHAT 闲聊     —— 应走闲聊通道，零检索

用法：
    uv run python scripts/eval_qa.py
    uv run python scripts/eval_qa.py --only IN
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
from app.core.settings import get_settings  # noqa: E402
from app.models.user import User  # noqa: E402
from sqlalchemy import select  # noqa: E402

DEMO_USER = "demo"
DEMO_PASSWORD = "Passw0rd123"
DEFAULT_KB = "kb_hr_policy"

CASES: list[tuple[str, str]] = [
    ("IN", "系统的向量库用的是什么"),
    ("IN", "项目评分规则包含哪几个维度"),
    ("IN", "用户注册需要填写哪些字段"),
    ("IN", "对话页面支持哪些功能"),
    ("IN", "大模型用的是什么"),
    ("IN", "前端用什么框架开发"),
    ("IN", "文档解析支持哪些格式"),
    ("IN", "后端用什么框架开发"),
    ("IN", "历史对话轮数默认是多少"),
    ("IN", "推理参数包括哪些"),
    ("NEG", "milvus支持哪几种距离度量"),
    ("NEG", "fastapi怎么做限流"),
    ("NEG", "qwen-max的计费标准"),
    ("NEG", "今天北京天气怎么样"),
    ("NEG", "如何做红烧肉"),
    ("CHAT", "你好"),
    ("CHAT", "你是谁"),
]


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


def ask(client: httpx.Client, base: str, token: str, query: str, kb_id: str) -> dict:
    payload = {"query": query, "kb_ids": [kb_id], "history": [], "history_turns": 5}
    started = time.perf_counter()
    first_token: float | None = None
    parts: list[str] = []
    meta: dict = {}
    done: dict = {}
    event = ""

    with client.stream(
        "POST",
        f"{base}/api/v1/chat/stream",
        json=payload,
        headers={"Authorization": f"Bearer {token}"},
    ) as response:
        if response.status_code != 200:
            response.read()
            return {"error": f"HTTP {response.status_code}"}
        for raw in response.iter_lines():
            if raw.startswith("event: "):
                event = raw[7:].strip()
                continue
            if not raw.startswith("data: "):
                continue
            try:
                data = json.loads(raw[6:])
            except json.JSONDecodeError:
                continue
            if event == "meta":
                meta = data
            elif event == "token":
                if data.get("delta") and first_token is None:
                    first_token = time.perf_counter() - started
                parts.append(data.get("delta", ""))
            elif event == "citation":
                meta["citations"] = len(data.get("items", []))
            elif event == "done":
                done = data

    return {
        "answer": "".join(parts).strip(),
        "first_token_ms": int((first_token or 0) * 1000),
        "total_ms": int((time.perf_counter() - started) * 1000),
        "retrieval_ms": meta.get("retrieval_ms", 0),
        "rerank_top1": meta.get("rerank_top1", 0),
        "context_count": meta.get("context_count", 0),
        "intent": meta.get("intent"),
        "refused": meta.get("refused"),
        "refused_by": done.get("refused_by"),
        "coverage": done.get("coverage", 0.0),
        "citations": meta.get("citations", 0),
    }


def percentile(values: list[float], ratio: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(int(len(ordered) * ratio), len(ordered) - 1)
    return ordered[index]


def main() -> int:
    parser = argparse.ArgumentParser(description="端到端问答评测")
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--only", choices=["IN", "NEG", "CHAT"], default=None)
    parser.add_argument("--kb", default=DEFAULT_KB, help="检索范围，默认课程演示知识库")
    parser.add_argument("--timeout", type=float, default=90.0)
    args = parser.parse_args()

    # 判定线取自配置，避免脚本与线上口径漂移（曾把 0.55 写死，配置改到 0.5 后判定不一致）
    coverage_threshold = get_settings().spec.reranker.coverage_threshold

    user_id, username = ensure_demo_user()
    token = create_access_token(user_id, username)

    cases = [c for c in CASES if args.only is None or c[0] == args.only]
    rows: list[dict] = []

    print(
        f"\n{'组':<6}{'query':<24}{'ft':>7}{'总':>7}{'检索':>7}{'top1':>7}"
        f"{'块':>4}{'引用':>5}{'覆盖':>7}  结果"
    )
    print("-" * 96)

    with httpx.Client(timeout=args.timeout, trust_env=False) as client:
        for group, query in cases:
            result = ask(client, args.base, token, query, args.kb)
            if "error" in result:
                print(f"{group:<6}{query:<24} {result['error']}")
                continue
            result["group"] = group
            result["query"] = query
            rows.append(result)

            if group == "CHAT":
                verdict = "闲聊通道"
            elif result["refused"]:
                verdict = "检索层拒答"
            elif result["refused_by"] == "generator":
                verdict = "生成层拒答"
            elif result["coverage"] >= coverage_threshold:
                verdict = "已溯源回答"
            else:
                verdict = "未溯源回答"

            print(
                f"{group:<6}{query:<24}"
                f"{result['first_token_ms'] / 1000:>6.2f}s"
                f"{result['total_ms'] / 1000:>6.2f}s"
                f"{result['retrieval_ms']:>6}ms"
                f"{result['rerank_top1']:>7.3f}"
                f"{result['context_count']:>4}"
                f"{result['citations']:>5}"
                f"{result['coverage']:>7.2f}  {verdict}"
            )

    print("-" * 96)
    rag_rows = [r for r in rows if r["group"] != "CHAT"]
    if rag_rows:
        ft = [r["first_token_ms"] for r in rag_rows]
        total = [r["total_ms"] for r in rag_rows]
        ret = [r["retrieval_ms"] for r in rag_rows]
        print(
            f"RAG 请求 {len(rag_rows)} 条 | 首 token P50={percentile(ft, 0.5) / 1000:.2f}s "
            f"P95={percentile(ft, 0.95) / 1000:.2f}s | "
            f"总耗时 P50={percentile(total, 0.5) / 1000:.2f}s "
            f"P95={percentile(total, 0.95) / 1000:.2f}s | "
            f"检索 P95={percentile(ret, 0.95)}ms"
        )

    for group, label in (("IN", "域内"), ("NEG", "域外"), ("CHAT", "闲聊")):
        subset = [r for r in rows if r["group"] == group]
        if not subset:
            continue
        if group == "IN":
            ok = sum(1 for r in subset if not r["refused"] and r["coverage"] >= coverage_threshold)
            print(f"{label} {len(subset)} 条：正常带引用回答 {ok} 条，误拒 {len(subset) - ok} 条")
        elif group == "NEG":
            refused = sum(1 for r in subset if r["refused"] or r["refused_by"] == "generator")
            print(
                f"{label} {len(subset)} 条：正确拒答 {refused} 条，漏答 {len(subset) - refused} 条"
            )
        else:
            fast = sum(1 for r in subset if r["retrieval_ms"] == 0)
            print(f"{label} {len(subset)} 条：走闲聊通道 {fast} 条")

    out = Path("logs") / "eval_qa.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n明细已写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
