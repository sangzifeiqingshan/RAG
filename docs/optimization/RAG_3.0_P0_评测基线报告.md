# RAG 3.0 P0 交付报告：真实质量评测体系

> 时间：2026-11-21 14:55 ｜ 依据：`RAG_3.0_真实质量验证与智能检索优化计划.md` P0
> 结论：**PASS**。全量测试 **515 passed**；基线已存档（run manifest）。
> ⚠️ 所有数字基于**合成语料**（synthetic=true）；真实企业文档仍 NO_DATA。

---

## 一、交付清单

| 交付 | 文件 |
|---|---|
| **问题级评测集**：12 类问题 × 22 条，字段齐全（question_type/difficulty/answerable/retrieval_keys/expected_version/scenario），全部 `synthetic: true` | `scripts/make_qa_dataset.py` → `data/eval/rag3/qa_gold/questions.json` |
| **检索指标补齐** | `evaluation/qa_metrics.py`：Recall@1/3/5/10、Precision@5、NDCG@5、MRR@10、HitRate + 拒答正确率 |
| **LLM 裁判（可开关）** | `evaluation/judge.py`：Answer Correctness + Faithfulness（temperature=0，解析失败返回 None 不编造） |
| **实验 run 存档** | `scripts/eval_rag.py` → `logs/eval_runs/<run_id>/{report.json,report.md}`：时间/git rev/引擎/配置快照/评测集 sha256/逐题明细 |
| 场景支持 | `version_conflict`（运行时构造 v1/v2）、`permission`（独立 kb → 期望拒答） |
| 测试 | `tests/test_qa_eval.py`（9 条） |

---

## 二、RAG 3.0 基线（run_id：`20261121_144905_9fc83382_baseline`）

| 指标 | 值 | 说明 |
|---|---|---|
| Recall@1 | 0.4737 | 排名第一即命中的比例 |
| Recall@3 / @5 / @10 | 0.6842 | @3 后不再增长——**top-8 截断后无长尾收益** |
| Precision@5 | 0.1158 | top-5 中证据占比低 → 噪音混入明显 |
| NDCG@5 | 0.5401 | |
| MRR@10 | 0.5789 | |
| 正确拒答率 | **1.0** | 无答案 2 条 + 权限不可见 1 条全部正确拒答 |
| Answer Correctness（judge） | **0.6562** | 16 条可答题 |
| Faithfulness（judge） | **0.8125** | 全部有据比例高 |
| 检索耗时 | 551 ms | |

**读法**：
1. **召回是短板**：hit_rate 0.68、Recall@1 只有 0.47——P1 的消融实验（通道组合/RRF/rerank）有了明确的靶子；
2. **拒答机制可靠**（1.0）——权限与无答案场景不乱答；
3. **Faithfulness 0.81 vs Correctness 0.66**：模型"说得有据"但"答得不够准"——部分问题（多跳/对比/跨文档）证据虽在但推理/排序不足。

---

## 三、过程中又踩一次口径坑（第三次）

第一版基线用 `expected_answer`（自然语言答案，如 "800 CNY, approved by Director"）做检索命中判定 → 命中率虚低（0.37）。

**修正**：新增 `retrieval_keys` 字段（词元列表，如 `["VP","800 CNY","Director"]`）专用于检索判定；`expected_answer` 保留给 LLM judge。修正后 hit_rate 0.37 → 0.68。

> 这是本项目第三次踩"评测口径"坑（bbox 坐标、表格行分隔符、答案串 vs 词元）。教训一致：**指标口径必须与被测对象的输出格式解耦，并在评测集 schema 里显式声明**。

---

## 四、场景验证

| 场景 | 结果 |
|---|---|
| `version_conflict` | v1（80 元）→ v2（100 元）双版本入库，active_version=2，问题按新版判定 |
| `permission` | 目标文档在隐藏 kb（用户上下文不含）→ 检索为空 → 正确拒答 |
| `unanswerable` | 2 条知识库外问题全部拒答 |

---

## 五、回归

| 项 | 结果 |
|---|---|
| 全量后端测试 | **515 passed**（+9：qa_metrics/judge 9 条） |
| ruff | 通过 |
| run 存档 | `logs/eval_runs/` 3 次运行可 diff |

---

## 六、P1 入口（下一步）

基线已存档，P1 实验的对照锚点就位：

1. **召回消融**（A–G 七组合）：`retrieve()` 加 `channels` 实验参数（默认=现行为）；
2. **RRF 实验**：k∈{30,60,120}、权重矩阵；
3. **Rerank 实验**：top_n/阈值；
4. **Query 对比**：rewrite on/off、Multi-Query。

每组实验跑同一评测集，结果与配置自动存档（P0-3 已就位）。
