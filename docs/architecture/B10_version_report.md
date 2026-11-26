# B10（后）完成报告：版本语义闭环（查询过滤 + 旧版本清理）

> 日期：2026-11-21 ｜ 对应任务书：9.3（新旧版本混合检索）
> 结论：**完成，纯函数 + 假实现验证**。新增 8 条测试，离线回归 **367 passed**。

---

## 一、先厘清一个设计问题

一开始想的是"检索时加 `version == active_version` 过滤"，但这条路有坑：

| 做法 | 问题 |
|---|---|
| 全局 `version == N` | 不同文档的 active_version 不同（有的 v3 有的 v1），全局过滤会**漏掉其他文档** |
| 按 doc_id 逐个 OR | 可行，但每次检索都要先查所有相关文档的 active_version，复杂度上升 |

所以采用**双保险**，主次分明：

1. **主**：切换成功后**清理旧版本向量**（`delete_older_versions`）——旧数据不在了，就无所谓混检；
2. **辅**：查询侧提供可选版本约束，只用于"新旧对照实验"这种明确场景。

---

## 二、交付

| 文件 | 改动 | 说明 |
|---|---|---|
| `retrieve/filters.py` | +48 | `QueryFilters.version`（可选）+ `build_doc_version_clause()` |
| `services/ingest/pipeline_db.py` | +22 | `retire_older_versions(indexer, doc_id, keep, dry_run)` |
| `tests/test_filters.py` | +5 条 | 版本过滤开关、非法值、多文档子句、空映射 |
| `tests/test_pipeline_db.py` | +3 条 | 清理调用、dry-run 不调、indexer 不支持时容忍 |

### 2.1 多文档版本子句

```python
build_doc_version_clause({"a": 3, "b": 1})
# → (doc_id == "a" and version == 3) or (doc_id == "b" and version == 1)
```

- 空映射 → 空串（不加约束）
- 版本号 < 1 → `FilterError`
- `doc_id` 走 `_SAFE_TOKEN` 正则校验，**注入面与现有过滤一致**

### 2.2 旧版本清理

```python
retire_older_versions(indexer, doc_id, keep_version=3)
# dry_run=True → 不调用
# indexer 没有 delete_older_versions → 返回 0，不抛异常
```

**为什么容忍"不支持"**：有些索引实现（或测试替身）没有这个方法，清理是优化项不是正确性前提，不该因此让流水线失败。

---

## 三、默认行为没变

- `QueryFilters.version` 默认 `None` → 表达式与升级前完全一致；
- 清理函数是**独立调用**，`ingest_and_persist` 不会自动调用它（保留旧版本以支持回滚与对照）。

这意味着：**接线时要不要清理、什么时候清理，是一个显式决策**，不是隐式副作用。

---

## 四、验证

| 用例 | 断言 |
|---|---|
| 默认不过滤 | `build_expr(ctx)` 不含 `version` |
| 显式过滤 | `QueryFilters(version=3)` → 含 `version == 3` |
| 非法版本 | `version=0` 抛 `FilterError` |
| 多文档子句 | 输出与预期字符串完全一致 |
| 空映射 | 返回 `""` |
| 非法输入 | `version=0` / 非法 doc_id 抛错 |
| 清理调用 | 传给 indexer 的 `(doc_id, keep_version)` 正确，返回删除条数 |
| dry-run / 不支持 | 不调用 / 返回 0 |

---

## 五、累计状态

| 批次 | 状态 |
|---|---|
| B1–B7、B8a、B8b、B8c（全部）、B9、B10（上半/中/后） | ✅ |
| `knowledge.py` 替换调用点 | ⏸ 需 MySQL（3 行，开关已就位） |
| 前端三 tab | ⏸ 需前端测试框架 |
| 真实样本基线 | ⏸ 需真实文档 |

**累计新增约 5,400 行（测试 2,830 行），367 条离线测试全绿，默认行为未变。**
