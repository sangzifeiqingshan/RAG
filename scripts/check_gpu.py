"""GPU 与本地模型自检：torch CUDA 可用性、bge-m3 编码耗时。

用法：
    uv run python -m scripts.check_gpu
    uv run python -m scripts.check_gpu --skip-embed
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.core.model_paths import is_local, local_dir, model_path  # noqa: E402
from app.core.settings import get_settings  # noqa: E402


def report_torch() -> bool:
    import torch

    print(f"torch 版本      : {torch.__version__}")
    print(f"CUDA 编译版本   : {torch.version.cuda or '无（CPU 构建）'}")
    available = torch.cuda.is_available()
    print(f"CUDA 可用       : {available}")
    if not available:
        return False

    index = torch.cuda.current_device()
    props = torch.cuda.get_device_properties(index)
    print(f"设备            : {torch.cuda.get_device_name(index)}")
    print(f"显存            : {props.total_memory / 1024**3:.1f} GB")
    print(f"算力            : sm_{props.major}{props.minor}")
    print(f"cuDNN           : {torch.backends.cudnn.version()}")
    return True


def report_models() -> None:
    cfg = get_settings()
    spec = cfg.spec
    for label, name in (
        ("嵌入模型", spec.embedding_model.dense.name),
        ("重排模型", spec.reranker.model),
    ):
        flag = "本地" if is_local(name) else "远端"
        print(f"{label:<8}      : {name} [{flag}] → {model_path(name)}")
        if is_local(name):
            size = sum(f.stat().st_size for f in local_dir(name).rglob("*") if f.is_file())
            print(f"{'':<18}  {size / 1024**2:.0f} MB")


def benchmark_embed() -> None:
    from app.services.ingest.embedder import embed_texts, get_embedder

    started = time.perf_counter()
    get_embedder()
    load_seconds = time.perf_counter() - started
    print(f"模型加载耗时    : {load_seconds:.1f}s")

    samples = [
        "混合检索通过 RRF 融合稠密、稀疏与 BM25 三路召回结果。",
        "父子分块用小分块建索引，用大分块送入大模型生成答案。",
        "Cross-Encoder 重排对候选段落做逐对打分，提升排序精度。",
        "引用溯源要求每条结论绑定到具体的文档段落与页码。",
    ]
    started = time.perf_counter()
    vectors = embed_texts(samples * 4)
    elapsed = time.perf_counter() - started

    dense_dim = len(vectors[0]["dense"])
    sparse_terms = len(vectors[0]["sparse"])
    print(f"编码样本        : {len(vectors)} 条")
    print(f"稠密维度        : {dense_dim}")
    print(f"稀疏非零项      : {sparse_terms}")
    print(f"编码总耗时      : {elapsed:.2f}s（{len(vectors) / elapsed:.1f} 条/秒）")


def main() -> int:
    parser = argparse.ArgumentParser(description="GPU 与模型自检")
    parser.add_argument("--skip-embed", action="store_true", help="跳过编码基准")
    args = parser.parse_args()

    gpu_ok = report_torch()
    print("-" * 56)
    report_models()

    if not args.skip_embed:
        print("-" * 56)
        benchmark_embed()

    print("-" * 56)
    print("结论：" + ("GPU 就绪" if gpu_ok else "GPU 不可用，将回退 CPU"))
    return 0 if gpu_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
