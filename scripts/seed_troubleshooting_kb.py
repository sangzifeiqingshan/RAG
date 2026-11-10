"""把故障排查手册样例文档走完整 API 链路入库，并实测问答。

流程与前端完全一致：注册/登录（图形验证码）→ 创建知识库 → 上传文档
→ 流式问答验证。作为「直接入库」的一次性执行脚本。

用法：
    uv run python -m scripts.seed_troubleshooting_kb
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import httpx  # noqa: E402
from app.core.cache import peek_captcha  # noqa: E402

BASE = "http://127.0.0.1:8000"

USERNAME = "kb_troubleshoot"
PASSWORD = "Passw0rd123"
KB_NAME = "后端故障排查手册"

DOCS = [
    ROOT / "data" / "kb_source" / "故障排查手册" / "数据库连接超时怎么排查.md",
    ROOT / "data" / "kb_source" / "故障排查手册" / "接口返回500怎么定位.md",
]


def _captcha(client: httpx.Client) -> tuple[str, str]:
    payload = client.get(f"{BASE}/api/v1/auth/captcha").json()
    return payload["captcha_id"], peek_captcha(payload["captcha_id"]) or ""


def _login(client: httpx.Client) -> str:
    captcha_id, code = _captcha(client)
    resp = client.post(
        f"{BASE}/api/v1/auth/login",
        json={
            "username": USERNAME,
            "password": PASSWORD,
            "captcha_id": captcha_id,
            "captcha_code": code,
        },
    )
    if resp.status_code == 401:
        # 用户不存在则先注册
        captcha_id, code = _captcha(client)
        resp = client.post(
            f"{BASE}/api/v1/auth/register",
            json={
                "username": USERNAME,
                "password": PASSWORD,
                "confirm_password": PASSWORD,
                "captcha_id": captcha_id,
                "captcha_code": code,
            },
        )
        resp.raise_for_status()
        return resp.json()["access_token"]
    resp.raise_for_status()
    return resp.json()["access_token"]


def _get_or_create_kb(client: httpx.Client, token: str) -> str:
    headers = {"Authorization": f"Bearer {token}"}
    existing = client.get(f"{BASE}/api/v1/kb", headers=headers).json()
    for kb in existing:
        if kb["name"] == KB_NAME:
            print(f"知识库已存在，复用 kb_id={kb['kb_id']}")
            return kb["kb_id"]
    resp = client.post(
        f"{BASE}/api/v1/kb",
        json={"name": KB_NAME, "description": "团队后端开发常见故障排查手册"},
        headers=headers,
    )
    resp.raise_for_status()
    kb = resp.json()
    print(f"创建知识库成功 kb_id={kb['kb_id']}")
    return kb["kb_id"]


def _upload(client: httpx.Client, token: str, kb_id: str, path: Path) -> None:
    headers = {"Authorization": f"Bearer {token}"}
    with path.open("rb") as handle:
        resp = client.post(
            f"{BASE}/api/v1/kb/{kb_id}/documents",
            headers=headers,
            files={"file": (path.name, handle, "text/markdown")},
            data={
                "chunk_size": "300",
                "chunk_overlap": "60",
                "retrieval_mode": "hybrid",
            },
        )
    if resp.status_code == 201:
        body = resp.json()
        doc = body["document"]
        print(f"  上传成功 {path.name}：chunk={doc['child_count']} written={body['written']}")
    else:
        print(f"  上传失败 {path.name}：{resp.status_code} {resp.text[:200]}")


def _ask(client: httpx.Client, token: str, kb_id: str, query: str) -> str:
    headers = {"Authorization": f"Bearer {token}"}
    payload = {"query": query, "kb_ids": [kb_id], "history": [], "history_turns": 5}
    parts: list[str] = []
    event = ""
    with client.stream("POST", f"{BASE}/api/v1/chat/stream", json=payload, headers=headers) as resp:
        for raw in resp.iter_lines():
            if raw.startswith("event: "):
                event = raw[7:].strip()
            elif raw.startswith("data: ") and event == "token":
                import json

                try:
                    data = json.loads(raw[6:])
                except json.JSONDecodeError:
                    continue
                parts.append(data.get("delta", ""))
    return "".join(parts).strip()


def main() -> int:
    with httpx.Client(timeout=120, trust_env=False) as client:
        token = _login(client)
        print(f"登录成功 username={USERNAME}\n")

        kb_id = _get_or_create_kb(client, token)

        print("\n上传文档：")
        for path in DOCS:
            _upload(client, token, kb_id, path)

        print("\n实测问答：")
        for query in ("数据库连接超时怎么排查", "接口返回500怎么定位"):
            started = time.perf_counter()
            answer = _ask(client, token, kb_id, query)
            elapsed = time.perf_counter() - started
            print(f"\n问：{query}")
            print(f"答：{answer[:200]}{'...' if len(answer) > 200 else ''}")
            print(f"耗时 {elapsed:.2f}s")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
