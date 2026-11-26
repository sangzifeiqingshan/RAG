# B8（上半）完成报告：结构感知分块 / 索引字段扩展 / 版本策略

> 日期：2026-11-21 ｜ 对应任务书：6.1–6.3（分块与索引）、9.3（一致性）、B8
> 结论：**可独立测试的部分已完成**；`knowledge.py` 接线推迟到 MySQL 可用时执行（见第六节）。

---

## 一、交付清单

| 文件 | 行数 | 职责 |
|---|---|---|
| `services/ingest/structure_splitter.py` | 296 | IR → StructuredChunk：表格不拆、图片带章节、标题做前缀、文本复用旧打包 |
| `services/ingest/indexer.py`（改） | +55 | 抽出纯函数 `build_row()`；`upsert_chunks(..., extras=)` 支持 dynamic field |
| `services/ingest/versioning.py` | 86 | `next_version` / `check_activation` / `plan_shadow`（纯函数，无 IO） |
| `tests/test_structure_splitter.py` | 258 | 10 条 |

---

## 二、结构感知分块：四条硬规则

| 规则 | 实现 | 测试断言 |
|---|---|---|
| **表格不拆散** | 一个表格 = 一个 parent；超长按 12 行一组切 child，**每个 child 重复表头** | `len(parents)==1` 且所有 child 的 `parent_id` 相同；每个 child 含 `表头：` |
| **标题带下属正文** | 标题文本作为 `heading_prefix` 拼进下一个文本 parent | parent.text 以 `第一章 总则` 开头 |
| **图片带章节** | `图片（退款流程）：{vision} {ocr}`，无任何文本则不产 chunk | 断言含章节 + 视觉描述 + OCR |
| **页眉页脚不入库** | `header/footer` 直接跳过 | 断言标题文字不出现在任何 chunk |

**为什么标题也要单独成 chunk**：用户可能只搜标题（"差旅管理制度"），如果标题只作为前缀藏在正文 chunk 里，向量会被正文稀释。

**超长文本仍走旧算法**：`split_parent_child` 的句子级原子单元 + 二分切分是经过测试的，直接复用，避免重写一遍分块逻辑。

---

## 三、索引字段扩展：不破坏现有 schema

```python
build_row(chunk, vector=..., digest=..., kb_id=..., ..., extra={"block_type": "table", ...})
```

- 走 Milvus 的 `enable_dynamic_field=True`，**不重建集合、不改现有字段**；
- `extra` 不允许覆盖核心字段（测试里用 `chunk_id` 尝试覆盖，断言失败）；
- `upsert_chunks` 新增可选参数 `extras=`，不传时行为与以前完全一致（零影响）。

新增字段：`block_type / section_path / table_id / image_id`（`parser_version` 留待接线时注入）。

---

## 四、版本切换：三个纯函数

| 函数 | 语义 |
|---|---|
| `next_version(current)` | None/0 → 1；否则 +1 |
| `check_activation(...)` | chunk 数必须等于向量数；抽样必须能召回；否则列出具体原因 |
| `plan_shadow(doc_id, current)` | 生成写入计划（含"旧版本保留待清理"说明），不执行 IO |

**为什么不在这里直接操作 Milvus/MySQL**：版本切换是"写到一半最危险"的操作，必须与真实数据库一起验证。把策略做成纯函数，接线时只需组合，不在接线时再造逻辑。

---

## 五、验证

| 项 | 结果 |
|---|---|
| 新增测试 | **10 passed** |
| 离线回归（30 个文件） | **304 passed** |
| ruff | All checks passed |
| 现有行为改动 | `upsert_chunks` 不传 `extras` 时完全一致；无其他调用点改动 |

---

## 六、为什么 B8 下半（接线）这次没做

`knowledge.py` 的接线要满足三个"必须验证"：

1. 入库后 MySQL `document_chunks` 与 Milvus 向量数一致；
2. `version=max+1` 写入后按 `doc_id + version` 能查回；
3. 切换 `active_version` 后检索仍只命中新版本。

**当前环境 MySQL/Milvus 容器未启动**（`.env` 已指向 127.0.0.1，但服务没起），任何接线都只能是"写完跑不了"。按任务书"不允许把未验证写成已完成"，这部分挂起。

**接线清单（已写好，MySQL 起来即可执行）**：

| 步骤 | 文件 | 动作 |
|---|---|---|
| 1 | `config/task_spec.yaml` + `settings.py` | 增加 `parsing.engine=legacy|layout`、`parsing.image_root`、`parsing.vision_enabled` |
| 2 | `services/knowledge.py` | 解析改调 `parse_to_ir`；分块改调 `split_ir`；图片走 `ImageStore`；视觉走 `enrich_ir_images` |
| 3 | `models/document.py` + Alembic | `documents.active_version`、`parse_version`、`chunk_strategy_version` 三个字段 |
| 4 | `services/ingest_jobs.py` | 增加 `stage` / `failed_stage` / `retry_count` / `parse_coverage` |
| 5 | 检索链路 | 查询加 `version == active_version` 过滤（失败关闭） |
| 6 | 回归 | 304 离线 + 需要 MySQL 的 69 条 API 测试 |

---

## 七、已知限制

| 限制 | 说明 |
|---|---|
| 文本 parent 的 `block_ids` 是"组内所有 block"，不是精确到 child | 精确映射需要改造旧算法返回区间，留给 B8 接线时评估 |
| 表格 child 固定 12 行 | 应按 token 自适应，等基准确认后再调 |
| 标题只入一个 child（无 parent） | 检索能命中；若需要 parent-child 一致，接线时补 parent |
| `parser_version` 未写入索引 | 等 `parse_to_ir` 接线时从 IR 读取 |

---

## 八、下一批（B9）

1. 前端文档结构预览：结构树 / 表格 / 图片三个 tab（复用现有设计体系）；
2. 解析质量反馈接口（正确/错误/表格结构错/OCR 错/章节关联错）；
3. 评测集骨架：12 类样本目录 + 标注模板；
4. 先把"能在本地跑起来"的部分做完，等 MySQL 可用再统一接线验证。
