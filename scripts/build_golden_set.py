"""生成评测集 golden_200.jsonl。

把 golden_set.py 里的 200 条结构化样本落成 JSONL，供 RAGAS 离线评测与
`scripts/eval.py` 消费。支持 `--smoke` 生成 50 条 CI 冒烟子集。

用法：
    uv run python -m scripts.build_golden_set
    uv run python -m scripts.build_golden_set --smoke
    uv run python -m scripts.build_golden_set --out data/eval/golden_smoke.jsonl --smoke
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.eval.golden_set import (  # noqa: E402
    KB_ID,
    all_samples,
    ci_smoke_subset,
)


def to_record(sample) -> dict[str, object]:
    return {
        "id": sample.qid,
        "type": sample.type,
        "question": sample.question,
        "ground_truth": sample.ground_truth,
        "expected": sample.expected,
        "kb_id": KB_ID,
        "doc": sample.doc,
        "gold_evidence": list(sample.gold),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="生成 golden_200 评测集")
    parser.add_argument("--out", default=str(ROOT / "data" / "eval" / "golden_200.jsonl"))
    parser.add_argument("--smoke", action="store_true", help="只生成 50 条 CI 冒烟子集")
    args = parser.parse_args()

    samples = ci_smoke_subset() if args.smoke else all_samples()
    out = Path(args.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)

    with out.open("w", encoding="utf-8") as handle:
        for sample in samples:
            handle.write(json.dumps(to_record(sample), ensure_ascii=False) + "\n")

    by_type: dict[str, int] = {}
    for sample in samples:
        by_type[sample.type] = by_type.get(sample.type, 0) + 1

    print(f"已生成 {len(samples)} 条评测样本 → {out}")
    for kind, count in by_type.items():
        print(f"  {kind:<16} {count} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
