# B8b 完成报告：入库流水线（依赖注入版）

> 日期：2026-11-21 ｜ 对应任务书：6.3 索引、9.1 任务状态、B8/B10 前半
> 结论：**流水线编排完成且可测**。9 条新测试，离线回归 **327 passed**。

---

## 一、为什么用"依赖注入"而不是直接调 Milvus

`knowledge.py` 里原来是一段"解析→切块→embed→写 Milvus→写 MySQL"的长流程，所有依赖写死。
新流水线把这五步抽成 `run_ingest(...)`，`embedder` / `indexer` / `image_store` / `ocr` / `vision`
全部作为参数传入：

| 好处 | 具体 |
|---|---|
| **可测** | 测试用 FakeEmbedder / FakeIndexer，不需要 MySQL 与 Milvus，照样验证计数、版本、extras、失败分支 |
| **可替换** | 换向量模型或索引实现只改注入点，流水线不动 |
| **可 dry-run** | `dry_run=True` 只跑到分块，不产生任何写入——上线前先看"会写什么" |
| **责任清晰** | 流水线只编排；IO 细节在 embedder / indexer / store 里 |

---

## 二、流水线的六个阶段

```
① parse_to_ir      结构化解析（layout 失败自动回退 legacy）
② enrich 图片      装饰图跳过 + 视觉描述（失败只降级）
③ split_ir         结构感知分块（表格不拆、图片带章节、标题做前缀）
④ embed            批量向量化（数量必须与 chunk 数一致，否则直接失败）
⑤ upsert_chunks    version = next_version(current)；extras 带 block_type/section_path/parser_version
⑥ check_activation chunk 数必须等于写入数，否则不激活并记 warning
```

### 失败策略（三档）

| 阶段 | 失败后果 |
|---|---|
| 解析 | `parse_to_ir` 内部已回退 legacy；再失败才抛 |
| 视觉 / OCR | **降级**：记 warning，继续入库 |
| 向量化 / 写索引 | **整体失败**：没写进去就不能算成功 |
| 激活校验 | 不激活，返回 `ok=False` + 具体原因（不删除旧版本） |

---

## 三、返回结构

```python
IngestResult(
    document_id, ir, plan,          # plan = ShadowPlan(version, keep_old, note)
    chunks,                          # StructuredChunk（含 block_type/section_path/table_id/image_id）
    written,                         # 实际写入条数（indexer 返回值）
    activation,                      # ActivationCheck(ok, reasons)
    warnings, stats,                 # stats: chunks / by_type / by_kind / parser / version
)
```

`result.ok` 的语义：**写入了、且（若有）激活校验通过**。调用方可据此决定是否切换 `active_version`。

---

## 四、验证（全部离线）

| 用例 | 断言 |
|---|---|
| 正常入库 | `written == len(chunks)`；version=1；extras 含 `block_type` 与 `parser_version=2.0.0` |
| 版本递增 | `current_version=3` → 写入 4 |
| dry-run | 不调用 indexer，`written=0`，`stats.dry_run=True` |
| 向量数不一致 | 抛 `ValueError`（不允许"少写几条也算成功"） |
| indexer 少写 | `activation.ok=False` + warning「激活校验未通过」 |
| 表格 | chunk 带 `table_id`，且文本含 `表头：` |
| 图片+视觉 | chunk 文本含视觉描述；`vision.calls==1`；`ir.stats.vision.described==1` |
| Markdown | 走 legacy，仍能正常入库 |
| IR 合法性 | 流水线产出的 IR 通过 `validate()` |

---

## 五、还没接的一层（很薄）

现在 `knowledge.py` 仍是旧路径。接线只剩三件事：

```python
# 1) 造依赖
store = ImageStore(settings.parsing.image_root)
embedder = lambda texts: embed_texts(texts)          # 现有函数直接用
indexer = MilvusIndexer()
# 2) 调流水线
result = run_ingest(path, doc_id, embedder=..., indexer=..., kb_id=..., current_version=doc.version)
# 3) 落 MySQL 元数据 + 切换 active_version（需要 documents.active_version 字段与迁移）
```

第 3 步需要 MySQL 才能验证（`active_version` 字段、迁移、检索过滤），所以仍未执行。
**为什么不在没有数据库时硬写**：切版本是"写到一半最危险"的操作，写完跑不了等于交付了未验证代码。

---

## 六、累计进度

| 批次 | 状态 |
|---|---|
| B1 审计+4 文档 / B2 IR / B3 PDF / B4 OCR / B5 表格 / B6 DOCX·PPTX / B7 图片视觉 / B9 评测 | ✅ |
| B8a 分块+索引+版本 | ✅ |
| **B8b 入库流水线** | ✅（本次） |
| B8c knowledge.py 接线 + 迁移 | ⏸ 需 MySQL |
| B10 前端结构预览 + 真实样本基线 + 全链路回归 | ⏸ 需 MySQL + 样本 |

**累计新增约 4,000 行（测试约 1,950 行），327 条离线测试全绿，现有调用方 0 处改动。**
