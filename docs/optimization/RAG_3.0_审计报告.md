# RAG 3.0 审计报告：真实质量基线与差距分析

> 审计时间：2026-11-21 14:40 ｜ 工程：`D:/A_Project/rag`
> 口径：**重新核对真实代码**（不采信历史报告），与任务书 3.0 目标逐项对照。

---

## 一、基线复核（实测）

| 项 | 实测值 |
|---|---|
| 后端测试 | **506 条**（collect 实测） |
| 前端测试 | **21 passed**（vitest 实测） |
| ruff | 通过（1 处 unsafe-fix 提示，非错误） |
| 环境 | MySQL/Milvus/Redis 运行中 |
| 合成 QA Recall@5 | legacy 1.0 / layout 0.9167（`logs/parsing_eval_rag.md`） |
| 真实企业文档指标 | **NO_DATA** |

---

## 二、检索层现状（真实代码）

### 2.1 主链路（`retrieve/pipeline.py`）

```
embed_query → 三路召回（dense/sparse/bm25, top_k 各 40）
→ rrf_fuse(k=60, weights=dense1.0/sparse0.8/bm25 0.6, fused 20)
→ rerank(BGE, normalize, top_n=8)
→ 父块回填 → 拒答判定（rerank 阈值 0.02 + coverage）
```

**实测确认的机制**：
- 召回模式只有 `dense` / `hybrid` 两档（`mode` 参数）——**没有单通道消融开关**；
- RRF 权重硬编码在 task_spec，无实验数据支撑；
- rerank 无 score 阈值过滤（`score_threshold` 只用于拒答判定），无动态 top_n。

### 2.2 多跳（`retrieve_multi_hop`）

- 规则 + LLM 混合：`plan_hop2`（0–2 条子查询，`should_hop` 规则先筛）；
- **只有一轮**额外检索；无最大轮数/Token 预算/循环检测/逐轮追踪；
- 合并去重：parent_id + 字符 3-gram Jaccard（0.85）。

### 2.3 Query 优化（`generate/rewrite.py`）

- **LLM 改写**（带对话历史，temperature=0，max_tokens=128）；
- 防膨胀保护（MAX_EXPANSION_RATIO）+ 失败回退原句；
- **没有**：Multi-Query、HyDE、Query Decomposition、意图路由（`router.route()` 只区分 rag/general/chitchat/faq 意图，不驱动检索策略）。

---

## 三、生成层与引用现状

| 机制 | 现状 | 差距（对照 3.0 要求） |
|---|---|---|
| 引用解析 | `resolve_citations`：`[[n]]` → Context + quote + coverage | **没有"引用是否支持结论"的验证指标**（只验证存在性+归属） |
| 拒答 | rerank 阈值 + coverage + `is_refusal` 探测 | 无可回答性分类（证据不完整/冲突/版本过期/权限） |
| 证据质量 | 无评分机制 | 无相关性/完整性/冲突检测 |
| 证据-结论分离 | prompt 隐式约束（引用格式） | 未显式强制"每个结论关联证据" |

---

## 四、评测体系现状 vs 3.0 要求

| 要求 | 现状 | 差距 |
|---|---|---|
| 问题评测集（12 类问题 + 标注字段） | 只有 12 条**解析 QA**（无 question_type/difficulty/answerable 等字段） | **缺**问题级评测集 |
| Recall@1/3/5/10 | 只有 @5/@10 | 补 @1/@3 |
| Precision@K / NDCG@K / Hit Rate | **缺**（只有解析层 table_precision） | **缺** |
| 生成层指标（Correctness/Faithfulness/Citation Accuracy…） | 全缺 | **缺**（需要 LLM-as-judge，成本可控） |
| 工程指标（首 Token/Token 消耗/缓存命中） | done 事件有 elapsed/coverage；QaEvent 表有 answer_from | 补 token 计数与检索 P50/P95 记录 |
| 实验可复现（参数+代码版本+结果存档） | CLI 有 `--compare`，但**不存实验元数据** | **缺** run manifest |
| 召回消融（A–G 七组合） | **缺**（mode 只有两档） | **缺** |
| RRF 参数实验 | **缺** | **缺** |

---

## 五、监控与反馈现状

- `qa_events` 表：question/answer_from/... 已记录通道；
- `answer_likes`：点赞/点踩已入库；
- **缺**：检索/生成耗时分布、Token 消耗、缓存命中率统计、引用异常率、拒答率报表、失败分类、反馈回流机制（反馈→评测样本）。

---

## 六、关键结论与优先级

### 结论 1：**评测先行**（P0 最高优先）
当前所有"优化"都没有可对比的基线：没有问题级评测集、没有 Precision/NDCG、没有实验存档。**P1/P2/P3 的任何改动都无法证明收益**。

### 结论 2：检索优化的入口是**消融实验**而非调参
`retrieve()` 不支持单通道/组合开关——先加实验开关（不改生产默认），再跑 A–G 消融，用数据说话。

### 结论 3：多跳有骨架但缺护栏
plan_hop2 已存在；缺预算/轮数/循环检测——**骨架可复用，补护栏后做对照实验**（普通 vs 多跳的准确率/成本）。

### 结论 4：生成层指标需要 LLM-as-judge
Faithfulness/Answer Correctness 无法纯规则计算；用主模型当 judge（temperature=0、每样本 1 次调用），成本 ≈ 评测集大小 × 1 次调用，可控。

### 结论 5：真实文档依旧 NO_DATA
沿用合成 QA（明确标记），所有结论限定"合成语料"；真实样本到位后重跑即为正式基线。

---

## 七、优先级与涉及文件

| 阶段 | 任务 | 涉及文件 |
|---|---|---|
| **P0** | 问题级评测集 schema（12 类问题字段）+ rag_metrics 补 Precision@K/NDCG/HitRate + LLM judge（answer correctness/faithfulness，可开关）+ 实验 run manifest | `evaluation/qa_dataset.py`（新）、`rag_metrics.py`、`evaluation/judge.py`（新）、`scripts/eval_parsing.py` → 新 `scripts/eval_rag.py` |
| **P1** | 召回消融开关（A–G）+ RRF k/weights 实验 + rerank top_n/threshold 实验 + Query 优化对比（rewrite on/off, multi-query） | `pipeline.py`（实验参数注入）、`fusion.py`、`rerank.py`、`generate/rewrite.py`、`scripts/eval_rag.py` |
| **P2** | 引用一致性验证指标 + 可回答性分类（5 类）+ 证据质量评分 | `generate/citation.py`、`pipeline.py`、新 `evaluation/answer_eval.py` |
| **P3** | 多跳护栏（max_rounds/token_budget/loop 检测/逐轮追踪）+ 检索路由（规则先行）+ 成本收益对照 | `generate/hop.py`、`pipeline.py`、`router.py` |
| **P4** | QaEvent 补字段（tokens/latency）+ 失败分类 + 反馈回流（反馈→评测样本）+ 前端报告页 | `models/metrics.py`、`api/v1/chat.py`、前端 |

---

## 八、风险与约束

| 风险 | 缓解 |
|---|---|
| LLM judge 成本/限流（429 已实测出现） | temperature=0、单次调用、可 `--no-judge` 跳过、429 重试已有 |
| 实验改动破坏生产链路 | 消融/实验参数全部**默认注入**（不落 yaml 或默认=现行为） |
| 合成结论外推 | 所有报告显著标注 synthetic；真实样本到位重跑 |
| 多跳成本失控 | 轮数/Token 预算硬上限 + 逐轮日志 |
| 破坏权限/版本/引用机制 | 全部实验走 `UserContext`/`QueryFilters` 既有链路；506 测试回归 |
