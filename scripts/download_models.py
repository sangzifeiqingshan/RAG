"""下载 RAG 所需模型到本地 models/ 目录。

用法：
    uv run python -m scripts.download_models                 # 下载全部
    uv run python -m scripts.download_models --only bge-m3   # 只下载指定模型
    uv run python -m scripts.download_models --source hf     # 改用 HuggingFace 源

默认走 ModelScope（国内直连快），下载到 <项目根>/models/<短名>/。
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODELS_DIR = ROOT / "models"

MODEL_REGISTRY: dict[str, str] = {
    "bge-m3": "BAAI/bge-m3",
    "bge-reranker-v2-m3": "BAAI/bge-reranker-v2-m3",
}

REQUIRED_FILES = ("config.json",)


def _is_complete(target: Path) -> bool:
    return all((target / name).is_file() for name in REQUIRED_FILES)


def _download_modelscope(model_id: str, target: Path) -> None:
    from modelscope import snapshot_download

    snapshot_download(model_id, local_dir=str(target))


def _download_hf(model_id: str, target: Path) -> None:
    from huggingface_hub import snapshot_download

    snapshot_download(repo_id=model_id, local_dir=str(target))


def download(name: str, source: str, force: bool = False) -> bool:
    model_id = MODEL_REGISTRY.get(name)
    if model_id is None:
        print(f"[跳过] 未注册的模型：{name}")
        return False

    target = MODELS_DIR / name
    if _is_complete(target) and not force:
        size = sum(f.stat().st_size for f in target.rglob("*") if f.is_file())
        print(f"[已存在] {name} → {target}（{size / 1024**2:.0f} MB）")
        return True

    target.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    print(f"[下载中] {model_id} → {target}（源：{source}）")
    try:
        if source == "hf":
            _download_hf(model_id, target)
        else:
            _download_modelscope(model_id, target)
    except Exception as exc:  # noqa: BLE001
        print(f"[失败] {name}: {type(exc).__name__}: {exc}")
        return False

    elapsed = time.perf_counter() - started
    size = sum(f.stat().st_size for f in target.rglob("*") if f.is_file())
    print(f"[完成] {name} 用时 {elapsed:.0f}s，共 {size / 1024**2:.0f} MB")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="下载 RAG 模型到本地 models/ 目录")
    parser.add_argument(
        "--only",
        nargs="+",
        choices=sorted(MODEL_REGISTRY),
        help="仅下载指定模型",
    )
    parser.add_argument("--source", choices=["modelscope", "hf"], default="modelscope")
    parser.add_argument("--force", action="store_true", help="已存在时强制重下")
    args = parser.parse_args()

    targets = args.only or list(MODEL_REGISTRY)
    MODELS_DIR.mkdir(parents=True, exist_ok=True)

    failed = [name for name in targets if not download(name, args.source, args.force)]
    if failed:
        print(f"失败模型：{', '.join(failed)}")
        return 1
    print("全部就绪。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
