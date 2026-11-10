"""秒回通道的分帧推送：拼回去必须和原文一字不差，且不能把秒回拖成慢回。"""

from __future__ import annotations

import json
import time

from app.api.v1.chat import _stream_text

TEXT = (
    "员工出差住宿费实行分级限额管理，根据职级和城市等级确定具体报销额度。"
    "一线城市 P4 及以下每晚四百元，P5 至 P7 每晚六百元，P8 及以上每晚八百元。"
    "超出标准部分由个人承担，特殊情况需提前申请。"
)


def _deltas(chunks: list[str]) -> list[str]:
    out = []
    for chunk in chunks:
        for line in chunk.split("\n"):
            if line.startswith("data: "):
                out.append(json.loads(line[6:])["delta"])
    return out


def test_reassembles_to_original_text() -> None:
    assert "".join(_deltas(list(_stream_text(TEXT)))) == TEXT


def test_emits_multiple_frames() -> None:
    assert len(list(_stream_text(TEXT))) > 1


def test_empty_text_emits_nothing() -> None:
    assert list(_stream_text("")) == []


def test_tiny_text_keeps_single_frame() -> None:
    # 短到切不开时保持单帧，不为了「看起来在流式」硬加延迟
    chunks = list(_stream_text("可以。"))
    assert len(_deltas(chunks)) == 1


def test_total_time_is_bounded() -> None:
    """长答案靠加大块尺寸控制时长，不能靠加长等待。"""
    long_text = TEXT * 6
    started = time.perf_counter()
    chunks = list(_stream_text(long_text))
    elapsed_ms = (time.perf_counter() - started) * 1000
    assert "".join(_deltas(chunks)) == long_text
    assert elapsed_ms < 400
