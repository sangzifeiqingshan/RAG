# RAG 2.0 生产化优化实施计划

> 依据：`docs/optimization/RAG_2.0_生产化审计报告.md`
> 原则：**P0→P1→P2→P3→P4 顺序执行**；每阶段跑测试 + ruff + 兼容性检查 + 出报告；阶段不通过不进下一阶段。
> 环境前提：MySQL/Milvus **当前不可用**（见审计第一节），涉及真实双写的验收一律标 `BLOCKED`，不做假。

---

## 零、先决决策（阻塞 P0）

| 决策 | 选项 | 建议 | 影响 |
|---|---|---|---|
| **D-01 版本语义** | A: 同 doc_id 多 version；B: 每次上传新 doc_id | **A** | 决定 P0/P1 全部实现 |

**采用 A 的具体规则**：

1. `version = max(existing)+1`（无历史则 1）；
2. 文件 hash 与当前 active 版本完全一致 → **不建新版本**，直接返回（避免无意义重解析）；
3. 内容变化 / 用户点"重新解析" / 切换引擎 → 建新版本；
4. 新版本写入并校验成功后 `active_version` 切换；失败保留旧版本；
5. 检索默认只看 active_version；显式传 `version` 才查历史（需权限校验）。

---

## 一、P0：新解析引擎接入（最高优先级）

| 编号 | 任务 | 涉及文件 | 前置 | 验收 |
|---|---|---|---|---|
| P0-1 | `ingest_document` 增加 `engine` 参数（默认读 `spec.parsing.engine`，缺省 `legacy`），并**注入** indexer/embedder 以便测试 | `services/knowledge.py` | D-01 | legacy 路径行为不变（现有 3 个相关测试 + 手工比对） |
| P0-2 | 抽出 `services/ingest/document_pipeline.py`：`legacy` 分支复用现有逻辑；`layout` 分支走 `parse_to_ir → split_ir → embed → upsert → persist artifacts → activate` | 新建文件 + `knowledge.py` 调用 | P0-1 | 两个分支都能返回 `(doc, written, deleted, warnings)` 同构结果 |
| P0-3 | 版本生成与"内容未变"短路 | `document_pipeline.py`、`models/parsing.py` | P0-2 | 同文件重传不产生新版本；改内容产生 v2 且 v1 保留 |
| P0-4 | **双写一致性校验**：`written == len(chunks)` 且（能查时）Milvus `count` == 写入数，否则**不激活** | `document_pipeline.py`、`persist.py` | P0-2 | 少写场景下 `active_version` 不变（SQLite 用假 indexer 测；真库 BLOCKED） |
| P0-5 | 失败语义：解析失败/embedding 失败/写入失败 → 事务回滚 + doc.status=failed + 旧版本可检索 | 同上 | P0-4 | 三种失败各 1 条测试 |
| P0-6 | 结构产物落库接入：`save_parse_artifacts` + `mirror_child_chunks` + `activate_version`（layout 分支） | `document_pipeline.py` | P0-2 | 结构预览 API 对 layout 入库的文档返回非空 |

**测试方案**
- 新增 `tests/test_document_pipeline.py`（SQLite + FakeIndexer/FakeEmbedder）：legacy/layout 双分支、版本递增、内容未变短路、少写不激活、三类失败、镜像与结构表行数。
- 回归：`pytest backend/tests/test_ingest_pipeline.py test_pipeline_db.py test_persist_artifacts.py`。
- ruff；`grep` 确认 `parsing.engine` 已被读取。

**风险**：`ingest_document` 是唯一写入口，改动波及上传接口与任务状态机。
**回滚**：`engine` 默认 `legacy`；新增分支独立文件，回滚只需删调用分支。

---

## 二、P1：检索端版本过滤与生命周期闭环

| 编号 | 任务 | 涉及文件 | 前置 | 验收 |
|---|---|---|---|---|
| P1-1 | 检索按 doc 的 active_version 过滤：`build_doc_version_clause(active_versions)` 拼进 expr | `retrieve/pipeline.py`、`filters.py` | P0 | 表达式含版本子句；无 `parse_state` 的历史文档按 version=1 兼容 |
| P1-2 | 显式 `version` 查询：`QueryFilters.version` 透过 API 传入，需权限校验 | `api/v1/chat.py`、schemas | P1-1 | 传历史版本返回历史块；越权 403 |
| P1-3 | 语义缓存加版本维度：`_key(kb_ids, version_signature)` | `services/qa_cache.py` + 调用处 | P1-1 | 版本切换后不命中旧答案（用 Redis 实测，Redis 可用） |
| P1-4 | 删除清理新表与缓存：`_purge_document` 补 4 表 + cache 失效 | `services/knowledge.py` | P0 | 删除后 4 表 0 行、缓存 key 失效 |
| P1-5 | 旧版本清理策略：`retire_older_versions` 接入"切换成功后延迟清理"任务 | `services/knowledge.py`、`pipeline_db.py` | P0-4 | 清理只删 <active 的版本；可 dry-run |

**测试**：`test_version_lifecycle.py`（SQLite）+ qa_cache 单测（Redis 可用则真跑，不可用则 skip 并标 `BLOCKED`）。

**风险**：过滤过严导致搜不到 → 用"无状态即不约束"兼容；缓存键变更导致命中率降 → 可配置开关。

---

## 三、P2：复杂文档评测体系

| 编号 | 任务 | 产出 |
|---|---|---|
| P2-1 | 12 类样本规范 + 合成样本生成器（明确标注 `synthetic`） | `data/eval/document_parsing_v2/samples/`、`scripts/make_eval_samples.py` |
| P2-2 | 指标补齐：文本完整率、重复率、双栏阅读序、标题层级准确率、跨页表格连续性 | `evaluation/*.py` |
| P2-3 | 批量评测输出 JSON + **Markdown 报告**，支持 `--engine legacy|layout` | `scripts/eval_parsing.py` |
| P2-4 | `NOT_EXECUTED` / `NO_DATA` 标记机制 | 报告生成器 |
| P2-5 | 人工标注规范（已有 README，补 12 类字段说明） | `data/eval/document_parsing_v2/README.md` |

**验收**：一条命令产出 JSON + Markdown；每类文档有样本或明确 `NO_DATA`；**禁止**把合成结果写成生产效果。

---

## 四、P3：新旧引擎影子评测

| 编号 | 任务 | 产出 |
|---|---|---|
| P3-1 | 同一批样本分别跑 legacy / layout，落两份结果 | `logs/eval_legacy.json`、`logs/eval_v2.json` |
| P3-2 | 生成对比表（文本完整率/阅读序/表格结构/Recall@5/答案准确率/耗时） | `docs/optimization/RAG_2.0_影子评测报告.md` |
| P3-3 | 未跑项留空并标 `NOT_EXECUTED` | 同上 |

**约束**：真实样本缺失时，主表只放合成样本结果并**显著标注**；真实样本列为 `NO_DATA`。

---

## 五、P4：前端与工程质量

| 编号 | 任务 | 涉及文件 |
|---|---|---|
| P4-1 | 引入 vitest + @vue/test-utils（**需联网，先确认**） | `frontend/package.json` |
| P4-2 | 结构页补：章节树、原文/结果对照、版本对比、失败原因、阶段进度、分页/懒加载 | `DocStructureView.vue`、`api/structure.js` |
| P4-3 | 前端测试 9 类：章节树/表格/图片/OCR/版本切换/加载/错误/空数据/大文档分页 | `frontend/src/**/*.test.js` |

**验收**：`npm run test` 全绿（不再是只有 build）。

---

## 六、阶段门禁（每阶段必做）

```
1. 针对本阶段的单测 + 相关回归
2. ruff check（含新增文件）
3. 接口兼容性：现有 API 响应字段不变（对比测试）
4. 数据库结构：新增表/字段可 create_all（SQLite 验），真库迁移标 BLOCKED
5. 前端构建（涉及前端时）
6. 阶段报告写入 docs/optimization/
```

**不通过不得进下一阶段**；问题记入报告而不是掩盖。

---

## 七、最终验收报告的标注规则

| 标记 | 含义 |
|---|---|
| `PASS` | 有实际运行证据（命令 + 输出） |
| `FAIL` | 实际验证失败 |
| `BLOCKED` | 环境/外部条件阻塞（如无 MySQL/Milvus） |
| `NOT_EXECUTED` | 尚未执行 |
| `NO_DATA` | 缺少评测数据 |

**特别声明**：SQLite 通过 ≠ MySQL 通过；单测通过 ≠ 端到端通过。报告中逐项区分。

---

## 八、执行顺序与产出

| 阶段 | 产出 |
|---|---|
| P0 | 代码 + `docs/optimization/P0_引擎接入报告.md` |
| P1 | 代码 + `P1_版本闭环报告.md` |
| P2 | 评测框架 + `P2_评测体系报告.md` + 评测 JSON/Markdown |
| P3 | `P3_影子评测报告.md` |
| P4 | 前端 + `P4_前端与质量报告.md` |
| 收尾 | `RAG_2.0_生产化优化最终验收报告.md` |

---

## 九、明确不做（防止范围膨胀）

1. 不重写 `knowledge.py`（新增分支 + 注入，旧路径保留）；
2. 不引入新重量级依赖（除 vitest）；
3. 不改 embedding 模型/collection schema（只用 dynamic field）；
4. 不为"代码量"增加抽象；
5. 不删任何现有测试。
