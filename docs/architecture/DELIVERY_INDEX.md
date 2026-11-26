# 交付清单（总索引 · v3）

> 更新：2026-11-21 17:15 ｜ 工程：`D:/A_Project/rag`
> 覆盖三个阶段：**A. 文档解析 V2 升级** + **B. 生产化接入（P0–P4）** + **C. RAG 3.0 质量验证与智能检索**
> 环境：MySQL / Milvus / Redis 运行中；9 次 eval run 存档于 `logs/eval_runs/`

---

## 〇、总览

| 项 | A：V2 升级 | B：生产化 | C：RAG 3.0 | 合计 |
|---|---|---|---|---|
| 后端新增 | 5,368 行 / 34 文件 | 2,529 行 / 15 文件 | 1,680 行 / 8 文件 | **≈9,600 行** |
| 后端测试 | 147 用例 | 30 用例 | 42 用例 | **548 全绿** |
| 前端测试 | — | 21 条 | +2 条 | **23 全绿** |
| 文档 | 20 份 | 8 份 | 8 份 | **36 份** |
| 评测资产 | 骨架 | 12 类样本 | 问题级评测集 + 5 类实验报告 | 30+ 文件 |

**当前默认行为**：`parsing.engine: legacy`（layout 链路已真库验证，切配置即启用）；检索三路 + RRF(k=60, 1.0/0.8/0.6) + rerank(top_n=8) ——**全部参数经实验检验后保持现状**。

---

## 一、阶段 A：文档解析 V2 升级

| 批次 | 交付 |
|---|---|
| B1–B10 | IR 中间表示、PDF 布局/OCR/表格、DOCX/PPTX 结构化解析、图片存储与视觉分析、结构化分块、父子检索、解析评测骨架、结构预览页面 |

详见 `docs/architecture/` 下 20 份文档（ir_schema、pdf_layout、ocr、tables、acceptance 等）。

---

## 二、阶段 B：生产化接入 P0–P4

| 阶段 | 核心交付 | 状态 |
|---|---|---|
| P0 引擎接入 | `document_pipeline.py`、`knowledge` 引擎分支、版本化父块、双写校验（少写不激活） | PASS（端到端 + LLM 引用溯源实证） |
| P1 版本闭环 | 检索按 active_version 过滤、缓存版本签名、删除清理、回滚 API | PASS |
| P2 评测体系 | 12 类合成样本 + gold、指标（CER/IoU/阅读序/表格）、`--compare` 双引擎对比 | PASS |
| P3 影子对比 | 被 P2 的 `--compare --rag` 覆盖，真实数据 | PASS |
| P4 前端 | vitest 引入 + 21 条测试、章节树/分页/失败横幅 | PASS |

**修的 4 个真 Bug**：PDF 静默回退 legacy、跨版本主键冲突、Milvus 最终一致性（flush）、注入参数被局部覆盖。
**文档**：`docs/optimization/` 下环境拉起记录、P0/P1/P2/P4 报告、最终验收报告。

---

## 三、阶段 C：RAG 3.0（质量验证与智能检索）

### 3.1 P0 评测体系 → PASS

| 交付 | 说明 |
|---|---|
| 问题级评测集 | 22 题 × 12 类问题（`data/eval/rag3/qa_gold/questions.json`），字段含 question_type/difficulty/answerable/retrieval_keys/scenario |
| 指标补齐 | `qa_metrics.py`：Recall@1/3/5/10、Precision@5、NDCG@5、MRR、HitRate、正确拒答率 |
| LLM judge | `judge.py`：Answer Correctness + Faithfulness（可开关、失败 None 不编造） |
| 实验存档 | `eval_rag.py --ablation/--multi-hop/--weights/--multi-query` → `logs/eval_runs/<id>/`（git rev/配置快照/评测集 hash） |
| 基线 | Recall@1 0.47、Recall@5 0.684、Correctness 0.844、Faithfulness 0.875、**正确拒答率 1.0** |

### 3.2 P1 检索实验 → PASS（全部"保持现状"的否定结论）

| 实验 | 结论 | 决策 |
|---|---|---|
| 通道消融 A–G | 三路 0.7222 vs dense-only 0.4444（**+0.28**）；BM25 是关键通道 | 保持三路 |
| RRF k | 30/60/120 全同 | 不调 |
| RRF 权重网格 | 4 组全同 | 不调 |
| rerank top_n | 5/8/12 无影响 | 保持 8 |
| Multi-Query | 零收益 +80% 耗时 | 不启用 |

### 3.3 P2 生成质量 → PASS

- 引用一致性验证 `citation_support()`：**0.8214**（16 验 4 不支持，逐条定位：实体幻觉/doc_id 泄漏/错引）；
- 可回答性分类（no_evidence / weak_evidence / ok）接入 `RetrievalResult`；
- 证据质量评分。

### 3.4 P3 Agentic → PASS（否定结论）

- 多跳护栏重写：max_rounds/循环检测/字符预算/逐轮 `hop_trace`；
- 成本收益对照：**多跳零收益 + 28s/题 → 判定不启用**（改进路径已记录）；
- 检索路由规则 `routing.py`（可解释，生产默认未接线）。

### 3.5 P4 监控闭环 → PASS

- QaEvent 扩展 4 列（token 估算/引用数/可回答性/多跳轮数），真库自动加列；
- 失败分类 8 类规则（最上游优先）；
- 反馈回流：点踩 → 候选评测样本（`review_status=pending` 人工审核闸门）；
- 前端版本回滚入口 + vitest。

---

## 四、阶段报告索引（`docs/optimization/`）

| 阶段 | 报告 |
|---|---|
| 生产化 | `环境拉起记录` / `P0_引擎接入报告` / `P1_版本闭环报告` / `P2_评测体系报告` / `P4_前端与质量报告` / `RAG_2.0_生产化优化最终验收报告` |
| RAG 3.0 | `RAG_3.0_审计报告` / `RAG_3.0_真实质量验证与智能检索优化计划` / `P0_评测基线报告` / `P1_检索消融报告` / `P2_生成质量报告` / `P3_Agentic报告` / `P4_监控闭环报告` / `RAG_3.0_最终验收报告` |

实验存档：`logs/eval_runs/`（8 个 run：基线 ×2、消融、多跳对照、权重网格、Multi-Query、旧解析对比 ×2）+ `logs/parsing_eval_rag.md`。

---

## 五、修复的真 Bug（累计 5 个，全部真实链路暴露）

| # | Bug | 阶段 |
|---|---|---|
| 1 | V2 PDF 路径静默回退 legacy（签名不匹配被吞） | 生产化 P0 |
| 2 | 跨版本主键冲突 | 生产化 P0 |
| 3 | Milvus 最终一致性：入库后立刻检索看不到 | 生产化 P1 |
| 4 | 注入参数被局部 `None` 初始化覆盖（OCR 失效） | 生产化 P2 |
| 5 | `dense` 通道无条件执行（消融开关失效） | RAG 3.0 P1 |

> 共同模式：**"模块测试全绿，业务链路挂"**——这就是三个任务书都强调真实链路验证的原因。

---

## 六、诚实标注

| 项 | 状态 |
|---|---|
| 真实企业文档基线 | **NO_DATA**（唯一硬遗留；文档到位 → 重跑 `--compare --rag` + `eval_rag --judge`） |
| RAGAS / 答案判定自动化 | NOT_EXECUTED（judge 用主模型自研） |
| 评测报告前端页 / 检索过程展示 | NOT_EXECUTED（独立 UI 工作） |
| Multi-Query / 多跳 | 实验后**判定不启用**（有数据） |
| token 计数 | 字符估算（待接 LLM usage） |

---

## 七、复现命令

```bash
cd D:/A_Project/rag
.venv/Scripts/python.exe -m pytest backend/tests -q          # 548 条
cd frontend && npm run test && npm run build                 # 23 条 + 构建

# 解析对比（新旧引擎 × 解析质量 + RAG 效果）
PYTHONPATH=backend .venv/Scripts/python.exe -m scripts.make_eval_samples
PYTHONPATH=backend .venv/Scripts/python.exe -m scripts.eval_parsing --compare legacy,layout --rag

# RAG 3.0：问题级评测（judge）/ 消融 / 权重 / Multi-Query / 多跳对照
PYTHONPATH=backend .venv/Scripts/python.exe -m scripts.make_qa_dataset
PYTHONPATH=backend .venv/Scripts/python.exe -m scripts.eval_rag --engine layout --judge
PYTHONPATH=backend .venv/Scripts/python.exe -m scripts.eval_rag --ablation
PYTHONPATH=backend .venv/Scripts/python.exe -m scripts.eval_rag --weights
PYTHONPATH=backend .venv/Scripts/python.exe -m scripts.eval_rag --multi-query
PYTHONPATH=backend .venv/Scripts/python.exe -m scripts.eval_rag --multi-hop
```

---

## 八、git 提示

本任务改动/新增见各阶段报告；`git status` 中 `CaptchaField.vue`、`scripts/loadtest.py`、`start.ps1`、`星澜…答辩/preview/*.png` 删除为**非本任务改动**，提交前请自行确认。
