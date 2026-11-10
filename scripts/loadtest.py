"""并发压测：多路同时提问，量 TTFT / 总耗时 / 失败率。

评测脚本是串行跑的，p95 只反映「一个人问得快不快」。真实场景是多人同时用，
而这条链路里检索要跑本地 bge-m3 + reranker（吃 GPU / CPU），生成是网络 IO，
线程池和模型显存都会被抢。串行数据好看不代表并发不塌。

用法：
    uv run python -m scripts.loadtest --concurrency 5 --rounds 2
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import httpx  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.core.db import open_session  # noqa: E402
from app.core.security import create_access_token  # noqa: E402
from app.models.user import User  # noqa: E402

# 这些问法刻意避开问答对与语义缓存（否则 200ms 就秒回，压不到检索与生成）。
# 判断依据：响应 meta 里 context_count > 0 且 retrieval_ms 有值。
QUESTIONS = [
    "L4级事件由谁指挥",
    "差旅住宿标准按城市分几档",
    "保密的期限一般多久",
    "加班费按几倍算",
    "体检套餐包含什么项目",
    "公积金缴纳比例是多少",
]


def _token(username: str) -> str:
    with open_session() as db:
        user = db.scalar(select(User).where(User.username == username))
        if user is None:
            raise SystemExit(f"用户不存在：{username}")
        return create_access_token(user.id, user.username)


async def _one(client: httpx.AsyncClient, token: str, kb: str, query: str) -> dict:
    """发一次流式请求，记录首字与总耗时。"""
    started = time.perf_counter()
    ttft: float | None = None
    chars = 0
    done: dict = {}
    event = ""
    try:
        async with client.stream(
            "POST",
            "/api/v1/chat/stream",
            json={"query": query, "kb_ids": [kb], "skip_cache": True},
            headers={"Authorization": f"Bearer {token}"},
        ) as resp:
            if resp.status_code != 200:
                body = (await resp.aread()).decode("utf-8", "ignore")[:120]
                return {"query": query, "ok": False, "error": f"HTTP {resp.status_code} {body}"}
            async for line in resp.aiter_lines():
                if line.startswith("event:"):
                    event = line[6:].strip()
                elif line.startswith("data:"):
                    data = json.loads(line[5:])
                    if event == "token":
                        if ttft is None:
                            ttft = (time.perf_counter() - started) * 1000
                        chars += len(data.get("delta", ""))
                    elif event == "done":
                        done = data
    except Exception as exc:  # noqa: BLE001 - 压测要把任何异常都算作失败
        return {"query": query, "ok": False, "error": f"{type(exc).__name__}: {exc}"}

    total = (time.perf_counter() - started) * 1000
    return {
        "query": query,
        "ok": True,
        "ttft_ms": round(ttft if ttft is not None else total),
        "total_ms": round(total),
        "chars": chars,
        "channel": done.get("channel") or done.get("route") or "",
        "refused": done.get("refused_by") is not None,
    }


def _pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, round(p / 100 * (len(ordered) - 1))))
    return ordered[idx]


async def _run(base: str, token: str, kb: str, concurrency: int, rounds: int) -> list[dict]:
    # trust_env=False：本机代理会把 127.0.0.1 也劫持掉
    limits = httpx.Limits(max_connections=concurrency + 2, max_keepalive_connections=concurrency)
    async with httpx.AsyncClient(
        base_url=base, timeout=180, trust_env=False, limits=limits
    ) as client:
        rows: list[dict] = []
        for r in range(rounds):
            queries = [QUESTIONS[(r * concurrency + i) % len(QUESTIONS)] for i in range(concurrency)]
            rows.extend(await asyncio.gather(*(_one(client, token, kb, q) for q in queries)))
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--user", default="lcl")
    parser.add_argument("--kb", default="kb_2d273784d4")
    parser.add_argument("--concurrency", type=int, default=5)
    parser.add_argument("--rounds", type=int, default=2)
    args = parser.parse_args()

    token = _token(args.user)
    started = time.perf_counter()
    rows = asyncio.run(_run(args.base, token, args.kb, args.concurrency, args.rounds))
    wall = time.perf_counter() - started

    ok = [r for r in rows if r["ok"]]
    failed = [r for r in rows if not r["ok"]]
    print(f"并发 {args.concurrency} 路 × {args.rounds} 轮 = {len(rows)} 次请求，墙钟 {wall:.1f}s")
    print(f"成功 {len(ok)} / 失败 {len(failed)}")

    if ok:
        ttfts = [r["ttft_ms"] for r in ok]
        totals = [r["total_ms"] for r in ok]
        print("\n指标            p50       p95        max")
        print("-" * 44)
        print(f"{'TTFT(ms)':<12}{_pct(ttfts, 50):>8.0f}{_pct(ttfts, 95):>10.0f}{max(ttfts):>11.0f}")
        print(
            f"{'总耗时(ms)':<12}{_pct(totals, 50):>8.0f}"
            f"{_pct(totals, 95):>10.0f}{max(totals):>11.0f}"
        )
        print(f"\n吞吐 {len(ok) / wall:.2f} req/s，单请求平均 {statistics.mean(totals):.0f}ms")

    if failed:
        print("\n失败明细：")
        for r in failed[:5]:
            print(f"  {r['query']:<16} {r['error'][:100]}")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
