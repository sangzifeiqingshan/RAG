# RAG 3.0 P4 交付报告：生产监控、失败分类与反馈回流

> 时间：2026-11-21 16:30 ｜ 依据：`RAG_3.0_真实质量验证与智能检索优化计划.md` P4
> 结论：**PASS**。全量测试 **548 passed**；前端 **23 passed**；ruff 通过。

---

## 一、交付

| 交付 | 文件 | 说明 |
|---|---|---|
| **监控字段扩展** | `models/metrics.py` + `services/metrics.py` + `api/v1/chat.py` | QaEvent 新增 4 列：`token_count`（字符估算）/ `citation_count` / `answerability` / `hop_rounds`；rag 与 refuse 两条通道写入 |
| **失败分类** | `evaluation/failure_taxonomy.py` | 8 类可解释规则（recall_miss / rerank / insufficient_context / generation / citation / version / permission / none），**最上游优先**判定 |
| **反馈回流** | `evaluation/feedback_export.py` | 点踩（`messages.feedback=-1`）→ 候选评测样本导出，**`review_status=pending` 强制人工审核** |
| **前端版本回滚入口** | `views/DocStructureView.vue` + `api/structure.js` | 版本输入 + 回滚按钮（同版本禁用），调用后自动刷新；vitest 2 条 |
| 真库迁移 | `init_db` 自动加列 | 实测 `qa_events` 新增 4 列成功 |

---

## 二、失败分类规则（判定顺序 = 最上游优先）

```
1 不可答问题：正确拒答=none；错误放行=permission
2 可答问题被拒答 = recall_miss
3 expected_version 校验失败 = version
4 hit_rate=0 或 recall@5=0 = recall_miss
4.5 召回池有证据但被挤出 top-K（hit_rate=1 且 recall@5=0）= rerank
5 weak_evidence + judge 低分 = insufficient_context
6 证据充足但 judge 低分 = generation
7 回答正确但引用不被支持 = citation
```

任务书要求的 9 类失败中 8 类落地（"chunk 切分错误"需解析层独立评测，归入 P2 解析评测已覆盖）。`eval_rag.py` 逐题结果可直接用 `classify_failure` 汇总。

---

## 三、反馈回流（关键设计：人工审核闸门）

```
用户点踩（messages.feedback=-1）
  → export_negative_feedback() 导出 {question, answer, message_id, review_status:"pending"}
  → 人工审核：补充 expected_answer、修正证据
  → 加入 data/eval/rag3/qa_gold/questions.json（进入下一轮评测）
```

**设计约束**：`review_status` 恒为 `pending`，导出文件自带审核说明——**未经审核的反馈不进评测集**（任务书红线）。

---

## 四、监控字段的诚实说明

- `token_count` 是**字符估算**（len(answer)//2）：流式响应无 usage 数据；接 DashScope usage 字段后可换真实值（记录为后续项）；
- `answerability` / `hop_rounds` 来自检索层分类与多跳 trace，规则可解释。

---

## 五、回归

| 项 | 结果 |
|---|---|
| 全量后端测试 | **548 passed**（+10：失败分类/反馈导出/监控） |
| 前端测试 | **23 passed**（+2 回滚入口） |
| ruff | 通过 |
| 真库迁移 | `qa_events` 4 列自动加列成功 |

---

## 六、NOT_EXECUTED（如实）

| 项 | 原因 |
|---|---|
| 评测报告查看/实验对比的前端页面 | 需要后端报告查询 API + 前端路由（工作量独立，未在本轮） |
| 检索召回过程 / Reranker 排序结果的前端展示 | 需要在 chat 接口暴露召回明细（涉及响应体扩展） |
| 真实企业文档基线 | NO_DATA（等文档） |
| token 真实计数 | 需接 LLM usage 字段 |
