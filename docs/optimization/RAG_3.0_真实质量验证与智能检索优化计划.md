# RAG 3.0 真实质量验证与智能检索优化计划

> 依据：`RAG_3.0_审计报告.md` ｜ 原则：**先评测、再优化、后验证**
> 铁律：每次实验只改有限变量；结果与参数一起存档；合成样本显著标注；真实样本 NO_DATA。

---

## P0：真实质量评测体系（最高优先级）

| 编号 | 任务 | 产出 | 验收 |
|---|---|---|---|
| P0-1 | **问题级评测集 schema**：12 类问题（单事实/多条件/跨章节/跨文档/表格数值/时间/对比/多跳/模糊/无答案/过期版本/权限不可见），字段：question、expected_answer、evidence_chunk_ids、expected_version、question_type、difficulty、answerable、synthetic | `data/eval/rag3/qa_gold/*.json` + 模板 README | 12 类各 ≥2 条（合成）；字段全 |
| P0-2 | **检索指标补齐**：Precision@K、NDCG@K、HitRate、Recall@1/3（已有 @5/@10、MRR） | `rag_metrics.py` 扩展 | 单测覆盖 |
| P0-3 | **实验 run manifest**：每次评测记录 {时间、git rev、引擎、召回配置、rerank 配置、评测集 hash、结果}，存 `logs/eval_runs/` | `eval_runs/` 目录 + manifest 结构 | 两次运行可 diff |
| P0-4 | **LLM judge（可开关）**：Answer Correctness + Faithfulness（temperature=0，每样本 1 次）；`--no-judge` 跳过 | `evaluation/judge.py` | 2 条合成样本实测；429 重试复用 llm.complete |
| P0-5 | **基线报告**：当前配置（三路+RRF+rerank）在合成评测集上的完整基线 | `logs/eval_runs/<id>/report.md` | 基线数字存档，作为后续对照 |

## P1：检索质量与融合策略（全部基于 P0 评测集）

| 编号 | 任务 | 方法 | 验收 |
|---|---|---|---|
| P1-1 | **召回消融开关**：`retrieve()` 支持实验参数 `channels=["dense","sparse","bm25"]`（默认=现行为，不落生产配置） | 注入参数 | A–G 七组合各出一份报告 |
| P1-2 | **RRF 实验**：k∈{30,60,120}、权重组合（等权/当前/只dense加权） | 同一评测集跑矩阵 | 每组结论有数字 |
| P1-3 | **Rerank 实验**：top_n∈{5,8,12}、score 阈值过滤、相关性分布 | 同上 | 延迟 vs 准确率曲线 |
| P1-4 | **Query 优化对比**：rewrite on/off、Multi-Query（3 变体检索合并） | 同上 | 复杂问题（多条件/对比）单独看 |
| P1-5 | **自适应路由规则**：按 question_type 选择通道/权重（规则表），用 P0 评测集验证 | 规则表 + 测试 | 分类准确率 > 基线再考虑 LLM 路由 |

**门禁**：任何改动需 Recall@5/MRR 相对基线有可解释提升，且检索 P95 不劣化超 20%。

## P2：生成质量与证据可靠性

| 编号 | 任务 | 方法 |
|---|---|---|
| P2-1 | **引用一致性指标**：citation supports claim（judge 逐条验证"引用是否支持对应句子"）+ 引用指向校验（doc_id/parent 存在性，已有部分） | `evaluation/answer_eval.py` |
| P2-2 | **可回答性分类**：无证据 / 证据不完整 / 证据冲突 / 版本过期 / 权限不可见 → 不同处理（拒答/澄清/提示版本） | 检索层返回 `answerability` 字段 |
| P2-3 | **证据质量评分**：相关性（rerank 分）、完整性（coverage）、冲突检测（同主题不同值）、去重（已有 shingle） | 轻量规则 + 分数 |

**验收**：Faithfulness/Unsupported Claim Rate 有基线数字；拒答分类有测试。

## P3：复杂问题与 Agentic RAG（在 P0–P2 稳定后）

| 编号 | 任务 | 护栏 |
|---|---|---|
| P3-1 | **多跳强化**：max_rounds=2（可配）、token 预算、循环检测（子查询 shingle 重复→终止）、逐轮结果记录 | 硬上限 + 日志 |
| P3-2 | **问题分解**：复杂问题 → 子问题（复用 plan_hop2 扩展为 planner） | 每轮预算 |
| P3-3 | **检索路由**：按 question_type 决定 普通/多跳/表格检索/拒答（规则先行，P1 数据支撑） | 可解释规则表 |
| P3-4 | **成本收益对照**：普通 vs Agentic（准确率/Recall/耗时/Token/调用次数） | 只在收益>成本时建议启用 |

## P4：生产监控与闭环

| 编号 | 任务 |
|---|---|
| P4-1 | QaEvent 补字段：retrieval_ms/llm_ms/tokens/缓存命中/引用数 |
| P4-2 | 失败分类枚举（解析/切分/召回遗漏/排序/上下文不足/生成/引用/权限/版本）+ 统计 |
| P4-3 | 反馈回流：点踩样本导出为候选评测样本（人工审核后入集，**不直接当正确答案**） |
| P4-4 | 前端：评测报告查看 + 实验对比 + 版本回滚入口（复用已有 API） |

---

## 执行顺序与门禁

```
P0 评测体系 → 基线报告存档
  ↓（无基线不优化）
P1 检索实验（消融→RRF→rerank→query→路由）
  ↓（每步：假设→单变量实验→数字→结论）
P2 生成质量（引用一致性→可回答性→证据评分）
  ↓
P3 多跳/路由（护栏先行，成本收益对照）
  ↓
P4 监控闭环
```

每阶段：单测 + ruff + 全量回归（506 条不回退）+ 阶段报告 + 实验存档。

## 明确不做

1. 不为指标放宽权限/版本/缓存/引用机制；
2. 不引入 RAGAS 等新重量级依赖（judge 用主模型 + 自研指标）；
3. 不盲目加 Agent：P3 全部带成本收益对照；
4. 不修改评测集迎合结果；失败样本不删；
5. 不把合成结论写成真实业务效果。
