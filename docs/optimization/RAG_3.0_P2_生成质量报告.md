# RAG 3.0 P2 交付报告：生成质量与证据可靠性

> 时间：2026-11-21 15:30 ｜ 依据：`RAG_3.0_真实质量验证与智能检索优化计划.md` P2
> 结论：**PASS**。全量测试 **532 passed**；引用一致性真实验证完成，**4 条不支持引用被逐条定位**。
> ⚠️ 合成语料（synthetic=true）；真实企业文档 NO_DATA。

---

## 一、交付

| 交付 | 文件 |
|---|---|
| **可回答性分类**：`no_evidence / weak_evidence / ok`（规则，检索层自动打标） | `retrieve/pipeline.py`（`RetrievalResult.answerability`） |
| **引用一致性验证**：逐条验证"引用是否真正支持它所附着的句子"（不只验证存在性） | `evaluation/answer_eval.py` `citation_support()` |
| **证据质量评分** | `answer_eval.py` `evidence_quality()`（相关性/去重/数量） |
| 评测接入：`--deep-judge`、可回答性分布、引用支持率汇总 | `scripts/eval_rag.py` |
| 测试 | `tests/test_answer_eval.py`（10 条） |

---

## 二、实测结果（run：`20261121_152522_4cf585a4_p2`，22 题，deep-judge 开）

| 指标 | 值 |
|---|---|
| 可回答性分布 | ok 13 / weak_evidence 3 / no_evidence 6 |
| Answer Correctness | **0.8438** |
| Faithfulness | **0.8750** |
| **Citation Support Rate** | **0.8214**（16 条被验证，4 条不支持） |
| 正确拒答率 | 1.0 |
| 检索指标 | 与 P1 基线一致（recall@5 0.6842） |

---

## 三、4 条"不支持引用"逐条分析（这才是 P2 的核心产出）

| # | 陈述 | 裁判理由 | 分类 |
|---|---|---|---|
| 1 | "VP 报销 800 元，审批人是 **CEO**" | 证据中审批人与陈述不符 | **实体幻觉**：表格证据里是 Director，模型写成了 CEO |
| 2/3 | "文档 mixed_xxx 提到季度成本，flow_xxx 描述退款流程" | 证据只提到内容，**没提到文档 ID** | **内部 ID 泄漏**：跨文档问题回答不应引用 doc_id（用户不可见） |
| 4 | "Board 比 Staff 多 1200−300=900" | 证据中没有 Board 津贴数额 | **错误引用**：多跳计算用了未被召回的行 |

**每条都指向可执行的修复方向**：
1 → 表格行渲染含审批列已具备，需检查 rerank 后列信息是否被压缩丢失；
2/3 → prompt 明确"不要在回答中提及文档内部 ID"，并加输出过滤；
4 → 多跳问题需要表格数值行优先召回（P2b 已识别的同源问题）。

---

## 四、可回答性分布的解读

- `no_evidence` 6 = 3 条正确拒答 + 3 条召回未命中的可答题（与 hit_rate 0.68 一致）；
- `weak_evidence` 3 = 有证据但 top1 分数低/数量少——**这 3 条正是"证据相关但不完整"的候选**，P2-4 拒答机制的"澄清"策略应作用于它们。

---

## 五、跨 run 波动（如实记录）

Answer Correctness 从基线 run 的 0.656 → 本 run 0.844。两次 run 均为 temperature=0，差异来自：
- 上游 LLM 对同一 prompt 的非确定性（限流重试路径不同）；
- 本 run 换用了 retrieval_keys 修正后的检索结果（证据不同 → 回答不同）。

**结论**：单次 run 的 judge 分数有波动，正式对比需 **≥3 次 run 取均值**（评测 CLI 已支持，成本可控）。

---

## 六、回归

| 项 | 结果 |
|---|---|
| 全量后端测试 | **532 passed**（+10：answer_eval 10 条） |
| ruff | 通过 |
| 生产链路 | 零改动（answerability 只是新增字段；分类是只读规则） |

---

## 七、下一步（P3 入口）

1. **多跳护栏**：max_rounds/token 预算/循环检测/逐轮日志（`plan_hop2` 骨架已在）；
2. **检索路由**：按 question_type 决定通道——P1 分类型明细 + 本轮"多跳算术错引"都指向表格行优先召回；
3. **成本收益对照**：普通 RAG vs 多跳 RAG（准确率/耗时/Token）——用同一评测集跑。
