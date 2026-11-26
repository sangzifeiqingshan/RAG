"""Milvus 索引读写：集合结构、写入、按文档删除、统计。"""

from __future__ import annotations

from typing import Any

from pymilvus import DataType, MilvusClient

from app.core.settings import get_settings
from app.schemas.document import Chunk

TEXT_MAX_LENGTH = 16384
SCALAR_INDEX_FIELDS = (
    "doc_id",
    "kb_id",
    "tenant_id",
    "dept",
    "level",
    "doc_type",
    "chunk_type",
    "version",
)



def build_row(
    chunk,
    *,
    vector: dict,
    digest: str,
    kb_id: str,
    tenant_id: str,
    dept: str,
    level: str,
    version: int,
    doc_type: str = "",
    doc_date: str = "",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """构造一条 Milvus 行（纯函数，便于单测）。

    `extra` 通过 dynamic field 写入（block_type / section_path / table_id / image_id /
    parser_version 等）；不允许覆盖核心字段，避免破坏现有检索。
    """
    row: dict[str, Any] = {
        "chunk_id": chunk.chunk_id,
        "doc_id": chunk.doc_id,
        "kb_id": kb_id,
        "doc_type": doc_type,
        "doc_date": doc_date,
        "chunk_type": chunk.chunk_type,
        "parent_id": chunk.parent_id or "",
        "text": chunk.text,
        "page_no": chunk.page_no,
        "char_start": chunk.char_start,
        "char_end": chunk.char_end,
        "tenant_id": tenant_id,
        "dept": dept,
        "level": level,
        "version": version,
        "content_hash": digest,
        "dense": vector["dense"],
        "sparse": vector["sparse"],
    }
    for key, value in (extra or {}).items():
        if key not in row:
            row[key] = value
    return row


class MilvusIndexer:
    def __init__(self, collection: str | None = None, dim: int | None = None) -> None:
        cfg = get_settings()
        spec = cfg.spec
        self.collection = collection or cfg.collection_name
        self.dim = dim or spec.embedding_model.dense.dim
        self.client = MilvusClient(uri=cfg.milvus.uri, timeout=cfg.milvus.timeout_s)

    def close(self) -> None:
        self.client.close()

    def exists(self) -> bool:
        return self.client.has_collection(self.collection)

    def ensure_collection(self) -> None:
        if self.exists():
            return

        schema = self.client.create_schema(auto_id=False, enable_dynamic_field=True)
        schema.add_field("chunk_id", DataType.VARCHAR, is_primary=True, max_length=128)
        schema.add_field("doc_id", DataType.VARCHAR, max_length=64)
        schema.add_field("kb_id", DataType.VARCHAR, max_length=64)
        schema.add_field("doc_type", DataType.VARCHAR, max_length=16)
        schema.add_field("doc_date", DataType.VARCHAR, max_length=10)
        schema.add_field("chunk_type", DataType.VARCHAR, max_length=16)
        schema.add_field("parent_id", DataType.VARCHAR, max_length=128)
        schema.add_field("text", DataType.VARCHAR, max_length=TEXT_MAX_LENGTH)
        schema.add_field("page_no", DataType.INT32)
        schema.add_field("char_start", DataType.INT32)
        schema.add_field("char_end", DataType.INT32)
        schema.add_field("tenant_id", DataType.VARCHAR, max_length=64)
        schema.add_field("dept", DataType.VARCHAR, max_length=64)
        schema.add_field("level", DataType.VARCHAR, max_length=32)
        schema.add_field("version", DataType.INT32)
        schema.add_field("content_hash", DataType.VARCHAR, max_length=64)
        schema.add_field("dense", DataType.FLOAT_VECTOR, dim=self.dim)
        schema.add_field("sparse", DataType.SPARSE_FLOAT_VECTOR)

        index_params = self.client.prepare_index_params()
        index_params.add_index(
            field_name="dense",
            index_type="HNSW",
            metric_type="IP",
            params={"M": 16, "efConstruction": 200},
        )
        index_params.add_index(
            field_name="sparse",
            index_type="SPARSE_INVERTED_INDEX",
            metric_type="IP",
        )
        for field_name in SCALAR_INDEX_FIELDS:
            index_params.add_index(field_name=field_name, index_type="INVERTED")

        self.client.create_collection(
            collection_name=self.collection,
            schema=schema,
            index_params=index_params,
        )

    def flush(self) -> None:
        """强制刷写，让刚写入的向量立即可检索（Milvus 最终一致性）。

        入库后马上做检索测试/召回验证的场景必须调用，否则是时序抖动。
        """
        try:
            self.client.flush(collection_name=self.collection)
        except Exception:  # noqa: BLE001 - flush 失败不影响写入结果
            pass

    def upsert_chunks(
        self,
        chunks: list[Chunk],
        vectors: list[dict],
        kb_id: str,
        tenant_id: str,
        dept: str,
        level: str,
        version: int,
        content_hashes: list[str],
        doc_type: str = "",
        doc_date: str = "",
        extras: list[dict[str, Any]] | None = None,
    ) -> int:
        if not chunks:
            return 0
        if not (len(chunks) == len(vectors) == len(content_hashes)):
            raise ValueError("chunks / vectors / content_hashes 长度必须一致")

        if extras is not None and len(extras) != len(chunks):
            raise ValueError("extras 长度必须与 chunks 一致")

        rows: list[dict[str, Any]] = []
        for index, (chunk, vector, digest) in enumerate(
            zip(chunks, vectors, content_hashes, strict=True)
        ):
            rows.append(
                build_row(
                    chunk,
                    vector=vector,
                    digest=digest,
                    kb_id=kb_id,
                    tenant_id=tenant_id,
                    dept=dept,
                    level=level,
                    version=version,
                    doc_type=doc_type,
                    doc_date=doc_date,
                    extra=None if extras is None else extras[index],
                )
            )

        self.client.upsert(collection_name=self.collection, data=rows)
        return len(rows)

    def delete_doc(self, doc_id: str) -> int:
        result = self.client.delete(
            collection_name=self.collection,
            filter=f'doc_id == "{doc_id}"',
        )
        return int(result.get("delete_count", 0)) if isinstance(result, dict) else 0

    def delete_older_versions(self, doc_id: str, keep_version: int) -> int:
        result = self.client.delete(
            collection_name=self.collection,
            filter=f'doc_id == "{doc_id}" and version < {keep_version}',
        )
        return int(result.get("delete_count", 0)) if isinstance(result, dict) else 0

    def delete_hashes(self, doc_id: str, hashes: list[str]) -> int:
        if not hashes:
            return 0
        joined = ", ".join(f'"{digest}"' for digest in hashes)
        result = self.client.delete(
            collection_name=self.collection,
            filter=f'doc_id == "{doc_id}" and content_hash in [{joined}]',
        )
        return int(result.get("delete_count", 0)) if isinstance(result, dict) else 0

    def delete_chunk_ids(self, chunk_ids: list[str]) -> int:
        """按主键删除单个分块，用于预览页的块级删除。"""
        if not chunk_ids:
            return 0
        joined = ", ".join(f'"{chunk_id}"' for chunk_id in chunk_ids)
        result = self.client.delete(
            collection_name=self.collection,
            filter=f"chunk_id in [{joined}]",
        )
        return int(result.get("delete_count", 0)) if isinstance(result, dict) else 0

    def existing_hashes(self, doc_id: str) -> dict[str, str]:
        """返回该文档已入库的 {content_hash: chunk_id}。

        必须用 Strong 一致性：刚 upsert 完立刻查询，默认的 Bound 一致性
        可能读不到新写入的段，导致增量 diff 误判为"未入库"并重复写入。
        """
        rows = self.client.query(
            collection_name=self.collection,
            filter=f'doc_id == "{doc_id}"',
            output_fields=["chunk_id", "content_hash"],
            limit=16384,
            consistency_level="Strong",
        )
        return {row["content_hash"]: row["chunk_id"] for row in rows}

    def count(self) -> int:
        """用聚合查询统计行数；get_collection_stats 在段未 flush 时返回 0。"""
        rows = self.client.query(
            collection_name=self.collection,
            filter='chunk_id != ""',
            output_fields=["count(*)"],
            consistency_level="Strong",
        )
        if not rows:
            return 0
        return int(rows[0].get("count(*)", 0))
