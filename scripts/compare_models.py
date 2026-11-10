"""对比 qwen-max / qwen-plus / qwen-turbo 在同一份 prompt 上的生成速度。

绕开缓存与问答对，直接打模型：先用真实检索拿到证据，再用同一个 prompt
分别请求三个模型，看首字延迟与出字速度。答案内容一并打印，便于人工判断
质量是否掉档。
"""

from __future__ import annotations

import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.generate.llm import stream_chat  # noqa: E402
from app.services.generate.prompt import build_messages  # noqa: E402
from app.services.ingest.splitter import count_tokens  # noqa: E402
from app.services.retrieve.filters import UserContext  # noqa: E402
from app.services.retrieve.pipeline import retrieve  # noqa: E402

KB_ID = "kb_2d273784d4"
CTX = UserContext(tenant_id="t1", depts=[], levels=["public", "internal"], kb_ids=[KB_ID])

MODELS = ["qwen-max", "qwen-plus", "qwen-turbo"]
QUESTIONS = ["年假和病假分别怎么算", "报销要准备什么材料", "出差住宿标准是多少"]


def measure(messages: list[dict], model: str, retries: int = 3) -> dict:
    """429 是常态（免费额度有 QPS 限制），退避重试后再统计。"""
    last: Exception | None = None
    for attempt in range(retries):
        started = time.perf_counter()
        ttft = 0.0
        parts: list[str] = []
        try:
            for delta in stream_chat(messages, model=model):
                if not ttft:
                    ttft = (time.perf_counter() - started) * 1000
                parts.append(delta)
        except Exception as exc:  # noqa: BLE001
            last = exc
            if "429" in str(exc) or "limit_requests" in str(exc):
                time.sleep(3 * (attempt + 1))
                continue
            raise
        total = (time.perf_counter() - started) * 1000
        text = "".join(parts)
        speed = len(text) / max((total - ttft) / 1000, 0.001)
        return {
            "model": model,
            "ttft": ttft,
            "total": total,
            "chars": len(text),
            "speed": speed,
            "text": text,
        }
    raise RuntimeError(f"{model} 连续 {retries} 次被限流：{last}")


def main() -> None:
    rows: dict[str, list[dict]] = {model: [] for model in MODELS}
    for question in QUESTIONS:
        result = retrieve(question, CTX)
        messages = build_messages(question, result.contexts, None, 5)
        prompt_tokens = sum(count_tokens(item["content"]) for item in messages)
        print(f"\n== {question}（{len(result.contexts)} 段证据 / prompt {prompt_tokens} tokens）")
        for model in MODELS:
            row = measure(messages, model)
            rows[model].append(row)
            print(
                f"  {model:<11} ttft={row['ttft']:>5.0f}ms 总耗时={row['total']:>6.0f}ms "
                f"字数={row['chars']:>4} 速度={row['speed']:>5.0f}字/秒"
            )
            print(f"    {row['text'].replace(chr(10), ' ')[:90]}")
            time.sleep(2)

    print("\n== 汇总")
    for model, items in rows.items():
        print(
            f"  {model:<11} TTFT中位={statistics.median(i['ttft'] for i in items):>6.0f}ms "
            f"总耗时中位={statistics.median(i['total'] for i in items):>6.0f}ms "
            f"平均速度={statistics.mean(i['speed'] for i in items):>5.0f}字/秒"
        )


if __name__ == "__main__":
    main()
