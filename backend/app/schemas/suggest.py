"""推荐问题的响应模型。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class SuggestionOut(BaseModel):
    items: list[str]
    # cold=冷启动静态池随机；context=依据最近对话由大模型生成
    source: Literal["cold", "context"]
