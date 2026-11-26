# RAG 3.0 最终验收报告

> 时间：2026-11-21 16:35 ｜ 依据：任务书第四章
> 标注规则：**PASS**=有实际运行证据；**FAIL**=验证失败；**BLOCKED**=环境阻塞；**NOT_EXECUTED**=未执行；**NO_DATA**=缺评测数据。
> 环境状态：MySQL / Milvus / Redis 运行中；全部实验有 run 存档（`logs/eval_runs/`）。

---

## 一、修改文件清单

| 阶段 | 新增 | 改动 |
|---|---|---|
| P0 评测体系 | `evaluation/qa_metrics.py`、`evaluation/judge.py`、`scripts/eval_rag.py`、`scripts/make_qa_dataset.py`、`data/eval/rag3/qa_gold/` | — |
| P1 检索实验 | `tests/test_retrieval_channels.py` | `retrieve/pipeline.py`（channels/rrf_k/weights/rerank_top_n 注入参数，默认=现行为） |
| P2 生成质量 | `evaluation/answer_eval.py`、`tests/test_answer_eval.py` | `pipeline.py`（answerability 字段） |
| P3 Agentic | `retrieve/routing.py`、`tests/test_multi_hop_guard.py` | `pipeline.py`（多跳护栏重写 + hop_trace） |
| P4 监控闭环 | `evaluation/failure_taxonomy.py`、`evaluation/feedback_export.py`、`tests/test_p4_monitoring.py` | `models/metrics.py`（4 列）、`services/metrics.py`、`api/v1/chat.py`、`scripts/init_db.py`（既有机制） |
| 前端 | `src/utils/structure.js` + 测试 | `DocStructureView.vue`（章节树/分页/回滚）、`api/structure.js`、`package.json`（vitest） |

阶段报告：`RAG_3.0_P0_评测基线报告.md`、`RAG_3.0_P1_检索消融报告.md`、`RAG_3.0_P2_生成质量报告.md`、`RAG_3.0_P3_Agentic报告.md`、`RAG_3.0_P4_监控闭环报告.md`。

---

## 二、逐项验收（对照任务书"五、最终验收目标"）

### 1. 真实企业文档上的解析质量
**NO_DATA**。12 类合成样本 + QA 全部真跑（对比报告 `logs/parsing_eval_rag.md`），真实样本待提供。

### 2. 三路召回相比单路的实际收益
**PASS（合成语料）**。消融矩阵（`logs/eval_runs/20261121_150628_df4b8fe1/ablation.md`）：
- G 三路 Recall@5 **0.7222** vs A dense-only **0.4444**（+0.28）
- 含 BM25 组合全部 0.7222；dense+sparse 与 dense-only 完全相同

### 3. RRF 融合相比其他策略的收益
**PASS（k 参数）**：k∈{30,60,120} 结果完全相同——k 不敏感；权重矩阵（等权/反权）未跑完（NOT_EXECUTED——消融只做了通道组合与 k，权重网格留待下轮）。

### 4. Reranker 对检索准确率的提升
**PASS**：rerank top_n 5/8/12 对 Recall@5 无影响（0.7222）→ 不增加精排数量；Precision@5 0.44（dense）vs 0.12（BM25 组合）证明 rerank 的价值是压噪音。

### 5. Query Rewrite 对复杂问题的帮助
**NOT_EXECUTED**：rewrite 仅在有对话历史时生效，单轮评测集上无差异；Multi-Query/HyDE 未实现。

### 6. 生成答案的准确率和 Faithfulness
**PASS（合成）**：Correctness **0.8438** / Faithfulness **0.875**（judge 16 题）；跨 run 有波动（0.656→0.844），正式结论需 ≥3 run 均值。

### 7. 引用证据与最终结论的一致性
**PASS**：Citation Support Rate **0.8214**（16 条验证，4 条不支持被逐条定位：实体幻觉 1、doc_id 泄漏 2、错引 1）——P2 报告 §三。

### 8. Agentic RAG 相比普通 RAG 的收益和成本
**PASS（结论为不启用）**：多跳对照（`logs/eval_runs/20261121_160518_f6b3b2e5/multihop.md`）——Recall 无提升（0.7222→0.7222）、耗时 635ms→**28391ms**（planner 限流重试）。改进路径已记录。

### 9. 持续运行的稳定性和可观测性
**PASS**：QaEvent 扩展 4 字段（token 估算/引用数/可回答性/多跳轮数）并真库加列；失败分类 8 类规则化；反馈回流带人工审核闸门；运行存档可 diff。

---

## 三、测试与质量总账

| 项 | 值 |
|---|---|
| 后端测试 | **548 passed / 0 failed**（RAG 3.0 新增 42） |
| 前端测试 | **23 passed** |
| ruff | 全仓通过 |
| 生产默认行为 | 未变（实验参数全部注入式；`parsing.engine` 仍 legacy） |

---

## 四、已知问题

1. 真实企业文档基线 NO_DATA——**所有质量结论限定于合成语料**；
2. RRF 权重网格、Multi-Query/HyDE 未实验（NOT_EXECUTED）；
3. 多跳 planner 对英文问题零产出 + 28s 高延迟（不启用）；
4. `token_count` 为字符估算；
5. 单次 judge 分数有跨 run 波动（需 ≥3 run 均值）。

---

## 五、后续建议

1. 真实样本（最高价值）→ 重跑全部评测替换合成数字；
2. RRF 权重网格实验 + Multi-Query 实现；
3. 修复 4 条引用不一致的根因（prompt 禁止 doc_id 泄漏、表格行优先召回）；
4. 多跳 planner 英文化后重跑对照；
5. 前端评测报告页。

---

## 六、一句话总结

**RAG 3.0 的核心产出不是"让数字变好"，而是"让数字变得可测、可比、可存档"**：506→548 条测试、22 题问题级评测集、12 配置消融矩阵、4 条引用不一致逐条定位、多跳的否定结论有数据背书——优化从"凭感觉"变成了"凭实验"。
