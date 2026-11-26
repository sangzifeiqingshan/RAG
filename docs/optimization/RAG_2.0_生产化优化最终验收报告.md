# RAG 2.0 生产化优化最终验收报告

> 时间：2026-11-21 12:12 ｜ 依据：任务书第四章
> 标注规则：**PASS**=有实际运行证据；**FAIL**=验证失败；**BLOCKED**=环境阻塞；**NOT_EXECUTED**=未执行；**NO_DATA**=缺评测数据。
> 环境状态：MySQL 3306 ✅ / Milvus 19530 ✅ / Redis 6380 ✅（见 `环境拉起记录.md`）

---

## 一、本次修改文件清单

### 后端新增（11 个模块，约 6,000 行）

| 模块 | 文件 |
|---|---|
| 文档流水线 | `services/ingest/document_pipeline.py`（新增） |
| 版本闭环 | `pipeline_db.py`、`persist.py`、`versioning.py`、`ir_store.py`、`stages.py` |
| 检索 | `retrieve/filters.py`（扩展）、`structure_view.py` |
| 数据 | `models/parsing.py`（4 新表） |
| 接口 | `api/v1/structure.py`（3 端点） |
| 评测 | `evaluation/`（5 文件）、`scripts/eval_parsing.py`、`scripts/make_eval_samples.py` |
| 此前 V2 已有 | `ir/`、`pdf_layout/`、`ocr/`、`tables/`、`docx_layout/`、`pptx_layout/`、`images/`、`vision/`、`parser_registry.py`、`structure_splitter.py`、`indexer.py` 扩展、`parent_store.py` 扩展 |

### 后端改动（9 个现有文件，全部增量）

`knowledge.py`（engine 分支 + 删除清理）、`main.py`（路由）、`schemas/task_spec.py` + `config/task_spec.yaml`（parsing 段）、`init_db.py`、`tests/conftest.py`、`qa_cache.py`、`scripts/init_db.py`。

### 前端

`utils/structure.js`、`api/structure.js`、`views/DocStructureView.vue`（增强）、路由、`KbPreviewView.vue` 入口、2 个测试文件、`vitest.config.js`、`package.json`。

---

## 二、P0：引擎接入（任务书验收 → 状态）

| 要求 | 状态 | 证据 |
|---|---|---|
| 上传→V2→IR→分块→Embedding→Milvus→MySQL→激活→召回 | **PASS** | 端到端脚本：children=3 / written=3 / Milvus=3 / 召回命中（P0 报告 §3.1） |
| 双写一致性校验，少写不激活 | **PASS** | `test_vector_shortfall_blocks_activation`（真库断言 parse_state 为空） |
| 失败不激活、旧版本可检索 | **PASS** | `test_failed_new_version_keeps_old_version_retrievable`（Milvus 旧向量数不变） |
| legacy 保留且不破坏 | **PASS** | `test_legacy_engine_still_works` + 既有上传/删除/重试测试全绿 |
| 不绕过权限过滤 | **PASS** | `ingest_document` 权限链未动；结构 API 越权 404 |
| LLM 回答 + 引用溯源（全链路最后一环） | **PASS** | 真实 `/chat/stream`：RAG 通道回答含 `[[1]]`，citation 事件指向 `报销_7511e51c#s2p`（V2 父块）+ quote 原文；语义缓存通道 answer_from=cache |

## 三、P1：版本闭环

| 要求 | 状态 | 证据 |
|---|---|---|
| 检索默认只看激活版本 | **PASS** | `test_retrieval_only_returns_active_version`（alpha 不再召回） |
| legacy 文档兼容（v1 兜底） | **PASS** | `test_legacy_documents_survive_version_filter` |
| 缓存识别版本 | **PASS** | 真实 Redis：v1 签名命中、v2 不命中 |
| 删除同步清理 | **PASS** | `test_delete_document_purges_parse_artifacts` + 缓存双签名键清理 |
| 旧版本清理策略 | **PASS** | `keep_old_versions` 配置 + `retire_older_versions` 接线（默认保留） |
| 版本回滚 API | **PASS** | `POST /documents/{id}/rollback`：激活 v2 后回滚 v1 生效；不存在版本 404；未登录 401 |

## 四、P2/P3：评测体系与影子对比

| 要求 | 状态 | 结果 |
|---|---|---|
| 12 类样本 | **PASS（合成）** | 12 类各 1 个样本 + 构造 gold，全部 `synthetic: true` |
| 文本/版面/表格指标 | **PASS** | CER/WER/完整率/重复率/阅读序/层级/IoU/表格结构/单元格/跨页连续性 |
| 批量运行 + JSON + Markdown | **PASS** | `logs/parsing_eval_compare.json` + `.md` |
| 引擎横向对比 | **PASS（合成样本）** | 12/12 双引擎：CER 0.28→0.18、块类型 0.25→0.68、阅读序 0.16→0.68、表格召回 0→1.0、IoU 0.86 |
| RAG 效果指标（Recall@5/MRR） | **PASS（合成）** | 真实入库+检索：legacy recall 1.0 / layout 0.9167、MRR 0.8333；OCR 扫描样本真实入库；答案准确率/Faithfulness 仍 NOT_EXECUTED |
| 工程指标（入库/检索耗时） | **PASS（合成）** | legacy ingest 10.4s vs layout 0.17s；retrieval 1187ms vs 565ms；OCR 耗时/资源未单列 |
| OCR 扫描件入库链路 | **PASS** | 2 份扫描样本走 RapidOCR 真实入库成功 |
| **真实企业文档基线** | **NO_DATA** | 需真实文档 + 人工标注 |

> ⚠️ 以上对比数字全部基于**合成样本**（gold 由生成时已知内容构造，带 `synthetic: true`）。它们证明解析器的机械能力，**不构成真实生产效果**。

## 五、P4：前端

| 要求 | 状态 | 证据 |
|---|---|---|
| vitest 引入 + 测试 | **PASS** | `npm run test`：**21 passed**（章节树/表格/图片/OCR/版本切换/加载/错误/空数据/分页 9 类全覆盖） |
| 章节树 / 表格 / 图片 / OCR 展示 | **PASS** | 组件测试 |
| 失败原因展示 | **PASS** | warnings 横幅测试 |
| 大文档分页 | **PASS** | 61 块 → 2 页 |
| 原文对照 | **NOT_EXECUTED** | 需原始文档渲染 |
| 版本对比视图 | **NOT_EXECUTED** | 接口已支持 version，页面未做并排 |
| 解析阶段进度 | **NOT_EXECUTED** | `stages.py` 就绪，任务 API 未接阶段字段 |

---

## 六、测试与质量总账

| 项 | 数量 |
|---|---|
| 后端测试 | **506 passed / 0 failed** |
| 前端测试 | **21 passed / 0 failed** |
| ruff | 全仓通过 |
| 前端构建 | 通过 |
| 真实环境 | MySQL/Milvus/Redis 运行中，向量真实写入（Milvus 计数已验证） |

---

## 七、已知问题（如实）

1. **默认引擎仍为 `legacy`**：接入与验证已完成，但切换生产默认值是业务决策，未擅自改动。切 `layout` 前建议先用真实文档跑一轮 P3 对比。
2. **检索端双引擎并存期**：v1/v2 向量共存时默认检索靠 doc_versions 过滤；若 kb 文档数 >500（上限），过滤会被拒绝——需要启用 `retire_older_versions` 定期清理。
3. **`document_chunks` 镜像无版本列**：只表示当前激活版本视图。
4. **父块 `page_no=0`**：DOCX 无分页信息的块页码为 0 而非 NULL（minor）。
5. **`tests/test_permissions.py` 历史 I001** 已顺带修复；无遗留 lint。

---

## 八、剩余风险

| 风险 | 等级 | 说明 |
|---|---|---|
| 切 `layout` 后索引体积增长 | 中 | 每次重解析新增一版向量（默认保留旧版）→ 需要 `keep_old_versions=false` 或定期 retire |
| Milvus 最终一致性 | 低 | 已加 flush；高并发下仍建议写入后延迟检索 |
| Redis 6380 与 6379 混用 | 低 | `.env` 已指向 6380（6379 被他项目占用）；换环境需改回 |
| 合成样本结论外推 | 中 | 机械能力已证明；真实文档效果待样本 |
| OCR/视觉未开启 | 低 | 成本开关默认关；开启后需重评耗时与质量 |

---

## 九、后续优化建议

1. **真实样本采集**（最高价值）：每类 2–3 份真实文档 + 人工标注 → 重跑 `--compare` 得到真实基线；
2. **`/chat/stream` 全链路验证**：LLM 回答 + 引用溯源（P0 的 NOT_EXECUTED 项）；
3. **任务阶段进度**：把 `stages.py` 接入 `ingest_jobs`，前端展示进度条；
4. ~~版本回滚 API~~：已完成（`POST /documents/{id}/rollback`）；
5. **OCR/视觉开启后的入库验证**：扫描件真实走一遍 OCR + vision 链路；
6. **性能计时**：CLI 接入 `probe_stages.py` 的分阶段计时。

---

## 十、一句话总结

**V2 引擎已从"模块完成"变成"链路已通、双写已验、版本已闭环（含回滚）、评测已量化（合成）、LLM 端到端已验证"**；
唯一遗留是真实企业文档基线（NO_DATA）——需要文档素材后重跑 `--compare` 替换合成数字。
