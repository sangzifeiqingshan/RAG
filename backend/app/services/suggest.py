"""推荐问题：冷启动随机抽取 + 依据对话上下文生成追问。

两条路径分开实现，是为了让「没有对话时」完全不依赖大模型：
冷启动直接从业已审校过的静态问题池里随机取，零延迟、零成本、不会因为
限流或超时而空白；只有已经聊过几轮之后，才调用大模型按上下文推荐。
大模型调用失败时一律回退静态池，保证前端永远有内容可点。
"""

from __future__ import annotations

import random
import re
import threading
import time

from app.core.logging import get_logger
from app.services.generate.llm import complete

log = get_logger("services.suggest")

# 静态问题池：按主题分组，冷启动时每组最多取一条，保证推荐的问题不扎堆。
# 问题全部对齐知识库里的制度类语料，点开就大概率能检索到证据。
COLD_POOL: dict[str, tuple[str, ...]] = {
    "考勤假期": (
        "年休假有几天，怎么折算？",
        "事假和病假的工资怎么算？",
        "忘记打卡了怎么补卡？",
        "加班可以调休吗，多久内要用完？",
    ),
    "薪酬绩效": (
        "绩效工资的系数是怎么定的？",
        "年度奖金什么时候发？",
        "绩效考核连续两个季度待改进会怎样？",
        "公司给员工缴纳哪些社会保险？",
    ),
    "费用报销": (
        "出差住宿费的报销标准是多少？",
        "报销单要在多久内提交？",
        "单笔报销金额不同，审批人分别是哪一级？",
        "出差餐补是按天包干还是凭票报销？",
    ),
    "采购与合同": (
        "采购合同的付款节奏是怎么约定的？",
        "供应商准入需要满足哪些条件？",
        "合同用印需要走什么流程？",
        "招投标的评标办法有哪些？",
    ),
    "研发与发布": (
        "代码合并到主分支需要满足什么条件？",
        "生产环境变更需要谁审批？",
        "线上故障的分级和响应时限是怎样的？",
        "版本发布的窗口期是什么时候？",
    ),
    "安全与合规": (
        "哪些数据属于公司机密级数据？",
        "把公司文件上传到个人网盘合规吗？",
        "离职时数据权限怎么回收？",
        "发生数据泄露要多久内上报？",
    ),
    "客户服务": (
        "客户投诉的响应时限是多久？",
        "产品保修期多长，哪些情况不保修？",
        "退款审核需要几个工作日？",
        "客服工单的升级规则是什么？",
    ),
    "行政后勤": (
        "会议室怎么预订，超时了怎么办？",
        "办公用品申领的流程是什么？",
        "公务用车怎么申请？",
        "固定资产报废需要哪些手续？",
    ),
}

ALL_COLD: tuple[str, ...] = tuple(q for group in COLD_POOL.values() for q in group)


def cold_suggestions(limit: int = 4) -> list[str]:
    """从静态池随机取问题，尽量覆盖不同主题。"""
    themes = list(COLD_POOL)
    random.shuffle(themes)
    picked: list[str] = []
    for theme in themes:
        if len(picked) >= limit:
            break
        picked.append(random.choice(COLD_POOL[theme]))
    if len(picked) < limit:
        rest = [q for q in ALL_COLD if q not in picked]
        random.shuffle(rest)
        picked.extend(rest[: limit - len(picked)])
    return picked[:limit]


CONTEXT_SYSTEM = (
    "你是企业知识库问答系统的提问助手。根据用户最近的对话，推测他接下来最可能想问的"
    "问题，用于在界面上作为「推荐追问」展示。\n"
    "要求：\n"
    "1. 每行一个问题，不要编号、不要引号、不要解释；\n"
    "2. 问题要具体、口语化、能独立成立，不要出现「这个」「上面」等指代；\n"
    "3. 围绕公司制度、流程、标准、时限、金额、责任部门等可查证的内容；\n"
    "4. 不要重复用户已经问过的问题。"
)

_NUMBERING = re.compile(r"^\s*(?:[-*•]|\d{1,2}\s*[.、)）]|[（(]\d{1,2}[)）])\s*")
_BANNED = re.compile(r"^(问题|推荐|追问|建议)")


def _clean_lines(text: str, limit: int) -> list[str]:
    picked: list[str] = []
    seen: set[str] = set()
    for raw in text.splitlines():
        line = _NUMBERING.sub("", raw.strip()).strip().strip("\"'“”")
        if not line or _BANNED.match(line):
            continue
        if not 4 <= len(line) <= 40:
            continue
        if not line.endswith(("?", "？")):
            line = f"{line.rstrip('。.')}？"
        key = line.rstrip("？?")
        if key in seen:
            continue
        seen.add(key)
        picked.append(line)
        if len(picked) >= limit:
            break
    return picked


def _history_digest(history: list[dict], turns: int = 3) -> str:
    """把最近几轮对话压成简短摘要，控制提示词长度。"""
    lines: list[str] = []
    for turn in history[-(turns * 2) :]:
        role = "用户" if turn.get("role") == "user" else "助手"
        content = str(turn.get("content", "")).strip().replace("\n", " ")
        lines.append(f"{role}：{content[:220]}")
    return "\n".join(lines)


def contextual_suggestions(history: list[dict], limit: int = 4) -> list[str]:
    """按上下文生成追问建议；任何异常都返回空列表，由调用方回退静态池。"""
    if not history:
        return []
    digest = _history_digest(history)
    if not digest:
        return []
    messages = [
        {"role": "system", "content": CONTEXT_SYSTEM},
        {"role": "user", "content": f"最近的对话：\n{digest}\n\n请给出 {limit} 个追问。"},
    ]
    try:
        text = complete(messages, temperature=0.7, max_tokens=200)
    except Exception as exc:  # noqa: BLE001
        log.warning("上下文推荐生成失败，回退静态池：{}", type(exc).__name__)
        return []
    return _clean_lines(text, limit)


# 进程内短缓存：同一会话的同一轮对话只调一次模型。
# 前端在渲染、切换会话、发送完成后都可能触发请求，没有缓存会放大限流风险。
_CACHE: dict[tuple[str, int], tuple[float, list[str]]] = {}
_CACHE_TTL = 300.0
_LOCK = threading.Lock()


def cached_contextual(
    session_id: str, anchor: int, history: list[dict], limit: int = 4
) -> list[str]:
    key = (session_id, anchor)
    now = time.time()
    with _LOCK:
        hit = _CACHE.get(key)
        if hit is not None and now - hit[0] < _CACHE_TTL:
            return hit[1]
    items = contextual_suggestions(history, limit)
    if items:
        with _LOCK:
            if len(_CACHE) > 512:
                _CACHE.clear()
            _CACHE[key] = (now, items)
    return items


def clear_cache() -> None:
    """仅供测试使用。"""
    with _LOCK:
        _CACHE.clear()
