# B8c 完成报告：解析产物落库与版本状态

> 日期：2026-11-21 ｜ 对应任务书：6.3（结构落库）、9.3（一致性）
> 结论：**完成并用 SQLite 验证**（6 条测试）。离线回归 **348 passed**。
> 说明：本项目没有 Alembic，建表走 `Base.metadata.create_all`，所以新表可以在 SQLite 内存库直接验证。

---

## 一、交付

| 文件 | 行数 | 职责 |
|---|---|---|
| `models/parsing.py` | 118 | 4 张新表：blocks / tables / images / parse_state |
| `services/ingest/persist.py` | 190 | IR → 三表落库（按版本幂等）+ 版本激活 + 读取 |
| `tests/test_persist_artifacts.py` | 172 | 6 条（SQLite 内存库） |
| `scripts/init_db.py`、`tests/conftest.py`（改） | +8 | 注册新表元数据 |

**没有改动任何现有表**（`documents` / `document_chunks` / `parent_chunks` 原样）。

---

## 二、一个被测试抓出来的真 Bug

第一版把 `block_id` 单独做主键，结果：

```
sqlite3.IntegrityError: UNIQUE constraint failed: document_blocks.block_id
```

原因：`block_id` 是**位置型**（`doc:p3:t1`），同一文档的新旧两个版本会产生相同的 block_id。
而"影子写入"的前提恰恰是**两个版本必须共存**。改成 `(block_id, version)` 复合主键后通过。

> 这个 Bug 如果等到接线时才发现，表现出来会是"重解析直接失败"或"旧版本被覆盖"——都是数据事故级别。
> 用 SQLite 建表跑一遍，几分钟就暴露了。

---

## 三、四张表的设计要点

| 表 | 主键 | 关键字段 | 说明 |
|---|---|---|---|
| `document_blocks` | (block_id, version) | block_type / section_path / bbox_json / reading_order / status | 结构树与检索过滤用 |
| `document_tables` | (table_id, version) | headers_json / rows_json / merged_json / continuation_id | 前端能渲染原表 |
| `document_images` | (image_id, version) | image_path / image_hash / ocr_* / vision_* | OCR 与视觉描述分字段 |
| `document_parse_state` | doc_id | active_version / parser_* / chunk_strategy_version | 切版本只改这一行 |

两个取舍：
1. **JSON 用 Text 存**，不用 MySQL JSON 类型——SQLite 也能建表，测试不用起容器；
2. **版本进主键**，不删旧数据；清理是后台任务的事，不在写入路径上做。

---

## 四、幂等与版本语义

| 操作 | 行为 |
|---|---|
| 同版本重跑 | 先 `DELETE WHERE doc_id=? AND version=?`，再插入 → 不重复堆积 |
| 新版本写入 | 与旧版本共存（6 条测试里断言了 v1+v2 各 3 条，共 6 条） |
| 激活 | 只写 `document_parse_state.active_version`，不动其他表 |
| 读取 | `load_artifacts(doc_id)` 默认读 active_version；无状态返回空结构（不抛错） |

---

## 五、验证（SQLite，无需 MySQL）

| 用例 | 断言 |
|---|---|
| 落库计数 | blocks=3、tables=1、images=1；rows_json / merged_json 正确 |
| 同版本幂等 | 连跑两次仍是 3 条 |
| 双版本共存 | v1+v2 共 6 条 |
| 激活状态 | `load_active_version` 初始 None → 激活后为 2，parser_name 落库 |
| 读 active 版本 | `load_artifacts` 返回 v2，`section_path` 正确还原为数组 |
| 无状态文档 | 返回 `{"version": None, ...}` 空结构 |

---

## 六、还差最后一步（需 MySQL）

```python
# knowledge.py 里替换原解析段
ir = parse_to_ir(...)                       # 已有
chunks = split_ir(ir, ...)                  # 已有
save_parse_artifacts(session, ir, version)  # 本次新增
activate_version(session, doc_id, version)  # 本次新增
# 原 parent_chunks / Milvus 写入保持不变
```

之所以还没改 `knowledge.py`：它同时写 MySQL（chunks、jobs）与 Milvus，需要真实数据库验证"chunk 数 == 向量数"。**改一行的成本很低，验证的成本很高**——这一步必须等环境。

---

## 七、累计状态

| 批次 | 状态 |
|---|---|
| B1–B7、B8a、B8b、B8c（预备 + 落库）、B9、B10 上半 | ✅ |
| knowledge.py 接线 | ⏸ 需 MySQL |
| API 端点 + 前端三 tab | ⏸ 需 MySQL + 前端测试框架 |
| 真实样本基线 | ⏸ 需真实文档 |

**累计新增约 4,900 行（测试 2,400 行），348 条离线测试全绿，现有调用方 0 处改动。**
