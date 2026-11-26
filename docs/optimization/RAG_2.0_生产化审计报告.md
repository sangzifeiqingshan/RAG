# RAG 2.0 生产化审计报告

> 审计时间：2026-11-21 10:20 ｜ 工程：`D:/A_Project/rag`
> 口径：**以实际代码为准**，不采信既往报告；与设计文档不一致处单独标注。

---

## 一、环境现状（先测再说）

| 依赖 | 状态 | 证据 |
|---|---|---|
| MySQL 3306 | ❌ 不通 | `</dev/tcp/127.0.0.1/3306` 失败 |
| Redis 6379 | ✅ 通 | 端口可连（语义缓存/验证码依赖） |
| Milvus 19530 | ❌ 不通 | 端口失败 |
| Docker | ⚠️ 仅他项目容器 | `edu_agent_postgres` / `edu_agent_milvus` / `edu_agent_attu` 在跑，**不是本项目栈**（本项目用 MySQL + 自有集合名），不可复用 |

**结论**：P0 的"真实 MySQL + Milvus 双写验证"与 P2/P3 的"真实样本评测"当前 **BLOCKED**；
但代码改造、SQLite 级集成测试、前端测试、评测框架与合成样本可正常推进。

---

## 二、真实架构与调用链

### 2.1 上传入库（当前唯一生产链路）

```
POST /api/v1/kb/{kb_id}/documents
  └─ api/v1/kb.py: upload_document
      └─ knowledge.ingest_document(session, kb, owner_id, filename, payload, chunk_size, overlap, mode)
          ├─ 校验后缀/大小/重叠（SUPPORTED_SUFFIXES、MAX_FILE_BYTES=50MB）
          ├─ doc_id = _doc_id_for(kb_id, filename)        ← 文件名派生
          ├─ 落盘 upload_dir/{kb_id}/{filename}
          ├─ parsed = parse_document(path)                ← ★ legacy 引擎唯一入口（knowledge.py:216）
          ├─ parsed = enrich_images(parsed)               ← 旧 caption（串行、无缓存、无预算）
          ├─ chunks = split_parent_child(parsed.blocks)   ← 旧分块（表格会被切碎）
          ├─ plan = plan_incremental(chunks, existing)    ← 块级 hash diff
          ├─ 逐批 embed_texts + indexer.upsert_chunks(version=1)   ← ★ version 硬编码
          ├─ indexer.delete_hashes(stale)
          ├─ invalidate_bm25()
          ├─ save_parents(doc_id, kb_id, parents, version=1)       ← ★ version 硬编码
          ├─ doc 主记录 upsert（status/page_count/parent_count/child_count…）
          ├─ 重建 document_chunks 镜像（保留墓碑）
          └─ session.commit() + refresh_kb_counts
```

**关键事实**：`parse_document` 是唯一解析入口；V2 的 `parse_to_ir` / `split_ir` / `ingest_and_persist` **从未被业务代码调用**（`grep` 结果为空）。

### 2.2 检索问答

```
POST /api/v1/chat/stream
  └─ services/generate + retrieve
      └─ retrieve/pipeline.py
          ├─ UserContext(tenant/kb/dept/level) → build_expr()   ← 权限前置过滤
          ├─ HybridRecall: dense / sparse / bm25（expr 过滤）
          ├─ RRF 融合 → rerank → 生成 → 引用
          └─ qa_cache.lookup(query, kb_ids)                     ← ★ 缓存键只有 kb_ids
```

**关键事实**：检索表达式**没有任何版本约束**；语义缓存键**不含 doc/version**。

### 2.3 删除链路

```
DELETE /api/v1/documents/{doc_id}
  └─ knowledge.delete_document → _purge_document
      ├─ indexer.delete_doc(doc_id)        ← 删除该 doc 全部向量（未按 version）
      ├─ invalidate_bm25()
      ├─ 删 parent_chunks / document_chunks
      ├─ 删文件、删 doc 行
      └─ commit
```

**缺口**：不清理 `document_blocks / document_tables / document_images / document_parse_state`，不清 qa_cache。

---

## 三、新引擎接入现状（逐项核对）

| 项 | 设计/报告声称 | 实际代码 | 结论 |
|---|---|---|---|
| 配置开关 `parsing.engine` | 已就位 | **无任何代码读取**（`grep spec.parsing` 为空） | ❌ 死配置 |
| `knowledge.py` 接入 `parse_to_ir` | 待做 | 仍调 `parse_document` | ❌ 未接入 |
| 结构分块进入生产 | 已完成模块 | `split_ir` 仅测试使用 | ❌ 未接入 |
| 解析产物落库（4 表） | 已完成模块 | `save_parse_artifacts` 无调用方 | ❌ 未接入 |
| 版本切换 | 已完成模块 | 业务侧 `version=1` 硬编码 | ❌ 未生效 |
| 子块镜像 | 已补完 | 旧链路自己有镜像逻辑（重复实现） | ⚠️ 两套并存 |
| 结构预览 API/页面 | 已完成 | 数据源是 4 张空表 → **真实文档永远显示空态** | ⚠️ 页面是摆设 |
| 检索端版本过滤 | 提供纯函数 | 未接线 | ❌ 未接入 |

> **最重要的发现**：结构预览页面目前对任何真实上传的文档都显示"还没有解析结构"——因为生产链路根本不写这 4 张表。这不是"小瑕疵"，而是"功能已交付但不可用"。

---

## 四、缺陷清单（按影响排序）

| # | 缺陷 | 位置 | 影响 | 优先级 |
|---|---|---|---|---|
| D1 | V2 引擎完全未接入，`parsing.engine` 是死配置 | `knowledge.py:216` | 新能力对用户零可见 | **P0** |
| D2 | 解析产物 4 表从不写入 | 生产链路缺失 | 结构预览/版本管理全部失效 | **P0** |
| D3 | `version` 硬编码为 1（Milvus + parent_chunks） | `knowledge.py` | 无版本生命周期，重解析即覆盖 | **P0** |
| D4 | 无 MySQL/Milvus 双写校验（`written` 只累加） | `ingest_document` | 少写也显示成功 | **P0** |
| D5 | `doc_id` 由文件名派生 → 同名重传是覆盖 | `_doc_id_for` | **与"多版本共存"语义直接冲突** | **P0（需决策）** |
| D6 | 删除不清 4 张新表与语义缓存 | `_purge_document` | 残留结构与陈旧答案 | **P1** |
| D7 | 语义缓存键只有 `kb_ids` | `qa_cache._key` | 重解析后仍命中旧答案 | **P1** |
| D8 | 检索无版本约束 | `retrieve/pipeline.py` | 引入多版本后必然混检 | **P1** |
| D9 | 旧 caption 与新 vision 并存（两套） | `enrich_images` vs `vision/` | 维护分叉、行为不一致 | P1（技术债） |
| D10 | 前端只有编译验证，无单测 | `frontend/` | 页面回归无保护 | **P4** |
| D11 | 无真实样本与基线 | `data/eval/document_parsing_v2/` 仅骨架 | 无法证明质量提升 | **P2/P3** |
| D12 | 入库无阶段进度（只有 status） | `ingest_jobs` | 失败定位粗 | P1（低） |

---

## 五、D5 必须先决策（会影响 P0/P1 全部设计）

现状：`doc_id = hash(kb_id + filename)`，重传同名文件会**复用同一 doc_id**，Milvus 里旧向量按 hash diff 增删——这是"就地更新"，不是"新版本"。

两条路：

| 方案 | 做法 | 优点 | 代价 |
|---|---|---|---|
| **A. 同 doc_id 多 version**（推荐） | 保留 doc_id 派生规则；每次入库 `version=max+1`；旧版保留、激活切换；检索按 doc 的 active_version 过滤 | 与已完成的版本机制一致；引用链接（doc_id）不变 | 需要检索端按 doc 版本过滤（`build_doc_version_clause` 已备） |
| B. 每次上传新 doc_id | doc_id 加时间戳 | 实现最简单 | 用户会看到"同名文档多份"；引用/收藏/会话关联全部失效 |

**建议 A**，并在 P0 中同时处理"增量更新"与"版本"的关系：
- 内容未变（文件 hash 相同）→ 直接返回，不建新版本；
- 内容变化 → 新版本 + 激活；
- 用户点"重新解析"（引擎切换）→ 也建新版本，可回滚。

---

## 六、测试与质量现状

| 项 | 现状 |
|---|---|
| 离线测试 | 371 passed（新增 147 + 既有 224） |
| 依赖 MySQL 的 API 测试 | 69 条，本机无库 → 无法执行（BLOCKED） |
| 前端测试 | 0 条（无 vitest），仅 `npm run build` |
| ruff | 通过（`backend/tests/test_permissions.py` 有 1 处历史 I001） |
| 评测数据 | 骨架 + 模板，**无真实样本** |

---

## 七、任务优先级与涉及文件

| 阶段 | 任务 | 涉及文件 |
|---|---|---|
| **P0** | 引擎接入（注册表 + 依赖注入）、解析产物落库、版本生成、双写校验、失败不激活 | `services/knowledge.py`、`services/ingest/pipeline_db.py`、`parser_registry.py`、`models/parsing.py`、`api/v1/kb.py` |
| **P1** | 检索版本过滤接线、缓存加版本维度、删除清理新表/缓存、清理旧版本策略 | `retrieve/pipeline.py`、`retrieve/filters.py`、`services/qa_cache.py`、`services/knowledge.py`、`services/chat*.py`（调用处） |
| **P2** | 12 类评测集（合成 + 规范）、指标补齐（完整率/重复率/层级/跨页连续性）、批量 JSON + Markdown 报告、`NOT_EXECUTED` 标记 | `services/ingest/evaluation/*`、`scripts/eval_parsing.py`、`data/eval/document_parsing_v2/*` |
| **P3** | 新旧引擎影子对比报告 | `scripts/eval_parsing.py`、`docs/optimization/*` |
| **P4** | 前端完善（章节树/原文对照/版本对比/失败原因/分页）+ Vitest | `frontend/src/views/DocStructureView.vue`、`frontend/package.json`（新增 vitest） |

---

## 八、兼容性风险

| 风险 | 说明 | 缓解 |
|---|---|---|
| 改 `ingest_document` 破坏现有上传 | 它是唯一写入入口，涉及文件落盘/镜像/计数 | **保留原函数**，新增 `engine` 分支；默认 legacy；用参数注入 indexer/embedder 以便测试 |
| 版本机制与"同名重传覆盖"语义冲突 | 见 D5 | 先定方案 A，再动代码 |
| 检索加版本过滤导致"搜不到" | 若历史数据 version=1 而 active_version 未建 | 过滤条件做"状态缺失则不约束"的兼容：无 parse_state 的文档按 version=1 处理 |
| qa_cache 加版本维度导致命中率下降 | 键变多 | 键含 `active_version` 摘要；TTL 不变 |
| 删除清理新表失败影响主流程 | 与现有"向量删失败不阻断"策略一致 | 全部 try/except + 日志 |

---

## 九、审计结论

1. **V2 是"模块完成、链路未接"**：9 个模块有测试，但业务上只有 legacy 在跑；结构预览页面对真实文档恒为空态。
2. **P0 的核心不是"换个函数调用"，而是"版本语义"**：必须先定 D5（同 doc 多版本），否则接入后仍是无版本的覆盖式更新。
3. **当前环境只能做到"代码 + SQLite 集成测试"**：真实 MySQL/Milvus 双写验证、真实样本基线均 **BLOCKED**，最终验收报告必须如实标注。
4. **不允许的捷径**：只改配置宣称接入、用 mock 证明双写、为通过测试删用例——三条都会在验收报告里显式检查。
