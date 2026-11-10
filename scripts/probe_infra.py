"""基础设施连通性自检：MySQL / Redis / Milvus。

用法：
    uv run python -m scripts.probe_infra
    uv run python -m scripts.probe_infra --host 192.168.88.130
    MYSQL__HOST=192.168.88.130 MILVUS__HOST=192.168.88.130 uv run python -m scripts.probe_infra

退出码：全部连通 0，任一失败 1。
"""

from __future__ import annotations

import argparse
import socket
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.core.settings import AppSettings  # noqa: E402


def tcp_probe(host: str, port: int, timeout: float = 2.0) -> tuple[bool, float, str]:
    started = time.perf_counter()
    sock = socket.socket()
    sock.settimeout(timeout)
    try:
        sock.connect((host, port))
        return True, (time.perf_counter() - started) * 1000, "TCP 可达"
    except OSError as exc:
        return False, (time.perf_counter() - started) * 1000, f"{type(exc).__name__}: {exc}"
    finally:
        sock.close()


def check_mysql(cfg: AppSettings) -> tuple[bool, str]:
    try:
        import pymysql

        conn = pymysql.connect(
            host=cfg.mysql.host,
            port=cfg.mysql.port,
            user=cfg.mysql.user,
            password=cfg.mysql.password.get_secret_value(),
            database=cfg.mysql.database,
            connect_timeout=3,
        )
        with conn.cursor() as cur:
            cur.execute("SELECT VERSION()")
            version = cur.fetchone()[0]
        conn.close()
        return True, f"MySQL {version} / db={cfg.mysql.database}"
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"


def check_redis(cfg: AppSettings) -> tuple[bool, str]:
    try:
        import redis

        client = redis.Redis(
            host=cfg.redis.host,
            port=cfg.redis.port,
            db=cfg.redis.db,
            password=cfg.redis.password.get_secret_value() if cfg.redis.password else None,
            socket_connect_timeout=3,
        )
        pong = client.ping()
        info = client.info("server").get("redis_version", "?")
        return bool(pong), f"Redis {info}"
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"


def check_milvus(cfg: AppSettings) -> tuple[bool, str]:
    try:
        from pymilvus import MilvusClient

        client = MilvusClient(uri=cfg.milvus.uri, timeout=cfg.milvus.timeout_s)
        collections = client.list_collections()
        client.close()
        return True, f"Milvus 可用，集合数={len(collections)}"
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"


def main() -> int:
    parser = argparse.ArgumentParser(description="基础设施连通性自检")
    parser.add_argument("--host", help="统一覆盖 MySQL/Redis/Milvus 的主机地址")
    args = parser.parse_args()

    cfg = AppSettings()
    if args.host:
        cfg.mysql.host = args.host
        cfg.redis.host = args.host
        cfg.milvus.host = args.host

    targets = [
        ("MySQL", cfg.mysql.host, cfg.mysql.port, check_mysql),
        ("Redis", cfg.redis.host, cfg.redis.port, check_redis),
        ("Milvus", cfg.milvus.host, cfg.milvus.port, check_milvus),
    ]

    print(f"{'服务':<8}{'地址':<24}{'TCP':<6}{'耗时':<9}详情")
    print("-" * 92)
    failed = 0
    for name, host, port, checker in targets:
        reachable, elapsed, tcp_msg = tcp_probe(host, port)
        if reachable:
            ok, detail = checker(cfg)
        else:
            ok, detail = False, tcp_msg
        if not ok:
            failed += 1
        mark = "OK" if ok else "FAIL"
        print(f"{name:<8}{host + ':' + str(port):<24}{mark:<6}{elapsed:>6.0f}ms  {detail}")

    print("-" * 92)
    if failed:
        print(f"失败 {failed} 项。检查虚拟机是否启动容器、端口是否发布、防火墙是否放行。")
        return 1
    print("全部连通。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
