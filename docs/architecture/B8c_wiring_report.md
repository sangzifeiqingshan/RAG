# B8c 收尾报告：配置开关 + 带落库的入库编排

> 日期：2026-11-21 ｜ 对应任务书：6.3、9.1、9.3
> 结论：**接线前的最后两块完成，且都用 SQLite 验证过**。离线回归 **353 passed**。
> 默认 `parsing.engine=legacy`，所以**现有行为零变化**。

---

## 一、交付

| 文件 | 行数 | 职责 |
|---|---|---|
| `schemas/task_spec.py`（改） | +13 | 新增 `ParsingConfig`（严格模式，字段有限定） |
| `config/task_spec.yaml`（改） | +9 | `parsing:` 段：engine / roots / vision / ocr / 预算 |
| `services/ingest/pipeline_db.py` | 92 | 流水线 + 落结构表 + 写 IR 文件 + 切 active_version |
| `tests/test_pipeline_db.py` | 176 | 5 条（SQLite） |

### 配置段

```yaml
parsing:
  engine: legacy              # legacy | layout（切成 layout 前先跑通回归）
  image_root: "data/images"
  ir_root: "data/ir"
  vision_enabled: false
  ocr_enabled: false
  max_vision_calls: 20
  ir_max_bytes: 20971520
```

`TaskSpec` 用的是 `extra="forbid"` 的严格模型，所以新增字段必须同步改 schema——**`test_spec.py` 的 24 条测试正好覆盖这一点**（yaml 能加载、非法值被拒）。

---

## 二、编排的核心约束：只有成功才切版本

```python
if dry_run or not result.ok:
    return result, {}          # 什么都不落
version = result.plan.to_version
save_parse_artifacts(...)      # 三张结构表
ir_store.save(...)             # data/ir/{doc_id}.json
activate_version(...)          # 只改 state 一行
```

**为什么这道闸必须存在**：向量写入少了几条，但版本已经切过去，用户就会搜到"半个文档"——比直接报错更糟。

---

## 三、验证（SQLite，全部可真跑）

| 用例 | 断言 |
|---|---|
| 首次入库 | blocks>0、tables=1、`active_version=1`、IR 文件存在、`parser_name=docx_layout`、`chunk_strategy_version=v2` |
| 二次入库 | 版本变 2，**v1 与 v2 的块数是 `per_version × 2`**（共存而非覆盖） |
| dry-run | `artifacts={}`、无 state、无 IR 文件 |
| 向量少写 | `result.ok=False`、`artifacts={}`、`active_version` 仍为空、blocks 表 0 行 |
| 指定版本 | `current_version=5` → 写入 6 |

---

## 四、现在的接线成本：真就三行

`knowledge.py` 里把原来的"解析 + 写库"段替换成：

```python
result, artifacts = ingest_and_persist(
    session, path, doc_id,
    embedder=embed_texts, indexer=MilvusIndexer(), kb_id=kb_id,
    engine=settings.spec.parsing.engine,     # 默认 legacy
    ir_store=IRStore(settings.spec.parsing.ir_root),
)
```

改完之后还可以用 `engine=legacy` 继续走旧路径，验证没问题再切 `layout`——**开关已经就位，切换是一行配置**。

---

## 五、为什么还是没动 `knowledge.py`

三个必须真库验证的点：

1. 原有 `document_chunks` / `parent_chunks` 的写入与新表**是否重复写**（两套 chunk 体系并存时要避免双写）；
2. `upsert_chunks` 的真实返回值与 Milvus 实际条数是否一致；
3. 检索链路是否需要同步加 `version == active_version` 过滤（不加会新旧混检）。

这三条任何一个错了都不是小节。没有 MySQL 就只能是"看起来对"。

---

## 六、累计状态

| 批次 | 状态 |
|---|---|
| B1–B7、B8a、B8b、B8c（预备/落库/配置+编排）、B9、B10 上半 | ✅ |
| knowledge.py 替换调用点 | ⏸ 需 MySQL（三行，开关已就位） |
| 检索端 version 过滤 | ⏸ 需 MySQL |
| API 端点 + 前端三 tab | ⏸ 需建表验证 + 前端测试框架 |
| 真实样本基线 | ⏸ 需真实文档 |

**累计新增约 5,100 行（测试 2,580 行），353 条离线测试全绿，现有调用方 0 处改动，默认行为未变。**
