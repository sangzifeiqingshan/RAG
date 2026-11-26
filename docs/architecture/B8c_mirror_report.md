# B8c 补完：子块镜像写入（`document_chunks`）

> 日期：2026-11-21 ｜ 对应任务书：9.3（MySQL 与 Milvus 一致性）
> 结论：**双写问题闭环**。新增 4 条测试，离线回归 **371 passed**。

---

## 一、解决的遗留问题

之前 `ingest_and_persist` 只写"解析产物三表"，但没写 `document_chunks`——那是 **Milvus 的关系库镜像**，前端分块列表、增量去重、墓碑机制全靠它。缺了这一步，接 `knowledge.py` 就会出现：

- Milvus 有向量，`document_chunks` 是空的 → 分块列表看不到、增量算不出；
- 或者两边各写各的 → 数量对不上。

现在它是流水线的一部分，**一次调用同时对齐三处**：Milvus 向量 / `document_chunks` 镜像 / 解析产物三表。

---

## 二、实现要点（与既有 `knowledge.ingest_document` 保持一致）

```python
mirror_child_chunks(session, doc_id, kb_id, chunks) -> int
```

| 规则 | 原因 |
|---|---|
| **只镜像 child** | parent 在 `parent_chunks`；Milvus 也只存 child |
| 先删未删除的旧镜像，再按当前切块重写 | 防止重复堆积；`ordinal` 重新编号 |
| **墓碑（deleted=True）的 hash 不写回** | 否则"用户删过的块"会被下次解析复活 |
| content_hash 用现有 `incremental.content_hash` | 与增量机制同一口径，不另造一套 |

`ingest_and_persist(..., mirror_chunks=True)` 默认开启，返回的 `artifacts` 里多一个 `chunks` 计数。

---

## 三、验证（SQLite）

| 用例 | 断言 |
|---|---|
| 镜像内容 | 行数 == child 数；`ordinal` 连续 0..n-1；`chunk_id` 与分块一致；hash 非空；`deleted=False` |
| 重复入库 | 行数不变（覆盖而非累加） |
| 墓碑 | 把一条标 `deleted=True` 再入库 → 该行保留、且新镜像里**不含同 hash**，存活行数 = 原数 − 1 |
| 关闭开关 | `mirror_chunks=False` → 0 行，`artifacts` 无 `chunks` 键 |

---

## 四、现在的接线真的只剩调用

```python
result, artifacts = ingest_and_persist(
    session, path, doc_id,
    embedder=embed_texts, indexer=MilvusIndexer(), kb_id=kb_id,
    engine=settings.spec.parsing.engine,
    ir_store=IRStore(settings.spec.parsing.ir_root),
)
# artifacts = {"blocks": .., "tables": .., "images": .., "chunks": ..}
```

原来 `knowledge.ingest_document` 里的"解析 → 切块 → 写镜像 → 写 Milvus"整段，现在对应这一处调用。

**仍然不改 `knowledge.py`**：它还要处理文件落盘、文档状态（`status`）、`refresh_kb_counts`、失败回滚与任务状态机。这些与本次升级无关，硬替换风险大于收益——等真实库能验证时再动，是更稳的顺序。

---

## 五、累计状态

| 批次 | 状态 |
|---|---|
| B1–B7、B8a、B8b、B8c（含镜像）、B9、B10（上半/中/后） | ✅ |
| `knowledge.py` 调用点替换 | ⏸ 需 MySQL（其余依赖已齐） |
| 前端三 tab | ⏸ 需前端测试框架 |
| 真实样本基线 | ⏸ 需真实文档 |

**累计新增约 5,500 行（测试 2,900 行），371 条离线测试全绿，默认行为未变（engine=legacy）。**
