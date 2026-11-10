"""查询重写：结合多轮历史把追问补全成可独立检索的完整问句。"""

from __future__ import annotations

from app.services.generate.llm import complete
from app.services.generate.prompt import build_rewrite_messages

MAX_EXPANSION_RATIO = 3.0


def rewrite(query: str, history: list[dict] | None = None, history_turns: int = 5) -> str:
    """重写失败或异常膨胀时回退原问句。"""
    text = query.strip()
    if not text or not history:
        return text

    try:
        rewritten = complete(
            build_rewrite_messages(text, history, history_turns),
            temperature=0.0,
            max_tokens=128,
        )
    except Exception:  # noqa: BLE001
        return text

    rewritten = rewritten.strip().strip("\"'“”")
    if not rewritten:
        return text
    if len(rewritten) > len(text) * MAX_EXPANSION_RATIO + 20:
        return text
    return rewritten
