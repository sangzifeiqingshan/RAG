"""离线入库编排：解析 → 父子分块 → 向量化 → Milvus 写入（块级增量）。

用法：
    uv run python -m scripts.ingest --path data/raw --kb-id kb_hr_policy
    uv run python -m scripts.ingest --path data/raw/note.pdf --kb-id kb_hr_policy --dry-run
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.core.logging import get_logger, setup_logging  # noqa: E402
from app.core.settings import get_settings  # noqa: E402
from app.services.ingest.caption import enrich_images  # noqa: E402
from app.services.ingest.embedder import embed_texts  # noqa: E402
from app.services.ingest.incremental import plan_incremental  # noqa: E402
from app.services.ingest.indexer import MilvusIndexer  # noqa: E402
from app.services.ingest.parent_store import save_parents  # noqa: E402
from app.services.ingest.parsers import SUPPORTED_SUFFIXES, parse_document  # noqa: E402
from app.services.ingest.splitter import split_parent_child  # noqa: E402

log = get_logger("scripts.ingest")


def collect_files(target: Path) -> list[Path]:
    if target.is_file():
        return [target]
    if not target.is_dir():
        raise FileNotFoundError(f"路径不存在：{target}")
    return sorted(
        path
        for path in target.rglob("*")
        if path.is_file() and path.suffix.lower() in SUPPORTED_SUFFIXES
    )


def build_doc_id(path: Path, base: Path) -> str:
    """文档 ID 由相对路径派生，保证内容变更后仍是同一文档，增量 diff 才能生效。"""
    try:
        relative = path.resolve().relative_to(base.resolve())
    except ValueError:
        relative = Path(path.name)
    digest = hashlib.sha1(relative.as_posix().encode("utf-8")).hexdigest()[:8]
    stem = path.stem.replace(" ", "_")[:32]
    return f"{stem}_{digest}"


def ingest_file(
    path: Path,
    base: Path,
    indexer: MilvusIndexer,
    kb_id: str,
    tenant_id: str,
    dept: str,
    level: str,
    version: int,
    dry_run: bool,
) -> dict:
    spec = get_settings().spec
    strategy = spec.chunk_strategy

    doc_id = build_doc_id(path, base)
    doc_type = path.suffix.lower().lstrip(".")
    if doc_type in {"png", "jpg", "jpeg"}:
        doc_type = "image"
    doc_date = time.strftime("%Y-%m-%d", time.localtime(path.stat().st_mtime))

    parsed = enrich_images(parse_document(path))
    chunks = split_parent_child(
        parsed.blocks,
        doc_id=doc_id,
        child_size=strategy.child_size,
        child_overlap=strategy.child_overlap,
        parent_size=strategy.parent_size,
        min_chunk_chars=strategy.min_chunk_chars,
    )
    parents = [c for c in chunks if c.chunk_type == "parent"]
    children = [c for c in chunks if c.chunk_type == "child"]

    existing = indexer.existing_hashes(doc_id) if indexer.exists() else {}
    plan = plan_incremental(children, existing)

    report = {
        "file": path.name,
        "doc_id": doc_id,
        "pages": parsed.page_count,
        "parents": len(parents),
        "children": len(children),
        "to_write": plan.written,
        "to_delete": plan.deleted,
        "written": 0,
        "deleted": 0,
        "warnings": parsed.warnings,
    }

    if dry_run or not plan.to_write:
        if plan.to_delete_hashes and not dry_run:
            report["deleted"] = indexer.delete_hashes(doc_id, plan.to_delete_hashes)
        if not dry_run:
            report["parents_saved"] = save_parents(
                doc_id, kb_id, parents, tenant_id, dept, level, version
            )
        return report

    indexer.ensure_collection()

    to_write = plan.to_write
    to_write_hashes = plan.to_write_hashes
    batch = spec.embedding_model.dense.batch_size
    written = 0

    for offset in range(0, len(to_write), batch):
        window = to_write[offset : offset + batch]
        vectors = embed_texts([chunk.text for chunk in window])
        written += indexer.upsert_chunks(
            chunks=window,
            vectors=vectors,
            kb_id=kb_id,
            tenant_id=tenant_id,
            dept=dept,
            level=level,
            version=version,
            content_hashes=to_write_hashes[offset : offset + batch],
            doc_type=doc_type,
            doc_date=doc_date,
        )

    report["written"] = written
    if plan.to_delete_hashes:
        report["deleted"] = indexer.delete_hashes(doc_id, plan.to_delete_hashes)

    report["parents_saved"] = save_parents(doc_id, kb_id, parents, tenant_id, dept, level, version)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="离线文档入库")
    parser.add_argument("--path", required=True, help="文件或目录")
    parser.add_argument("--kb-id", required=True, help="知识库 ID，如 kb_hr_policy")
    parser.add_argument("--tenant", default="t1")
    parser.add_argument("--dept", default="edu")
    parser.add_argument("--level", default="internal", choices=["public", "internal", "secret"])
    parser.add_argument("--version", type=int, default=1)
    parser.add_argument("--dry-run", action="store_true", help="只解析与分块，不写库")
    args = parser.parse_args()

    cfg = get_settings()
    setup_logging(cfg.log_level, cfg.log_dir, force=True)

    files = collect_files(Path(args.path))
    if not files:
        print("没有可处理的文件。")
        return 1

    target = Path(args.path)
    base = target if target.is_dir() else target.parent

    indexer = MilvusIndexer()
    started = time.perf_counter()
    totals = {"files": 0, "children": 0, "written": 0, "deleted": 0, "failed": 0}

    try:
        if not args.dry_run:
            indexer.ensure_collection()

        for path in files:
            try:
                report = ingest_file(
                    path=path,
                    base=base,
                    indexer=indexer,
                    kb_id=args.kb_id,
                    tenant_id=args.tenant,
                    dept=args.dept,
                    level=args.level,
                    version=args.version,
                    dry_run=args.dry_run,
                )
            except Exception as exc:  # noqa: BLE001
                log.exception("处理失败：{}", path.name)
                print(f"[失败] {path.name}: {type(exc).__name__}: {exc}")
                totals["failed"] += 1
                continue

            totals["files"] += 1
            totals["children"] += report["children"]
            totals["written"] += report["written"]
            totals["deleted"] += report["deleted"]
            pending = report["to_write"] if args.dry_run else report["written"]
            print(
                f"[{'预演' if args.dry_run else '入库'}] {report['file']:<28} "
                f"页={report['pages']:<3} parent={report['parents']:<3} "
                f"child={report['children']:<4} 写={pending:<4} 删={report['deleted']:<3}"
            )
            for warning in report["warnings"]:
                print(f"        ! {warning}")

        elapsed = time.perf_counter() - started
        print("-" * 78)
        print(
            f"文件 {totals['files']} 个（失败 {totals['failed']}），"
            f"child 共 {totals['children']}，写入 {totals['written']}，删除 {totals['deleted']}，"
            f"耗时 {elapsed:.1f}s"
        )
        if not args.dry_run:
            print(f"集合 {indexer.collection} 当前行数：{indexer.count()}")
    finally:
        indexer.close()

    return 0 if totals["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
