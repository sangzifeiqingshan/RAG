# B10（上半）完成报告：结构预览视图模型 + 批量评测 CLI

> 日期：2026-11-21 ｜ 对应任务书：第七章（前端预览的数据侧）、8.1（评测集运行）
> 结论：**数据侧完成**。6 条新测试，离线回归 **333 passed**。
> 前端页面与 API 端点依赖数据库，见第五节。

---

## 一、交付清单

| 文件 | 行数 | 职责 |
|---|---|---|
| `services/ingest/structure_view.py` | 118 | IR → 前端可视化 JSON（章节树 / 表格 / 图片三块） |
| `scripts/eval_parsing.py` | 168 | 批量评测 CLI：扫 samples+gold → 解析 → 评测 → 写 JSON |
| `tests/test_structure_view.py` | 250 | 6 条 |

---

## 二、结构预览视图模型

### 输出结构

```json
{
  "doc_id": "...", "filename": "...", "page_count": 12,
  "parser": "pdf_layout@2.0.0",
  "counts": {"sections": 5, "blocks": 42, "tables": 3, "images": 4},
  "sections": [
    {"title": "第三章 住宿标准", "path": ["差旅制度", "住宿标准"],
     "blocks": [
       {"block_id": "...", "type": "table", "page_no": 3, "bbox": [60,120,520,210],
        "text_preview": "职级 | 标准 ...",
        "table": {"row_count": 2, "col_count": 3, "headers": [[...]], "rows": [[...]],
                  "structure_confidence": 0.9, "retrieval_text": "表格主题：..."}},
       {"block_id": "...", "type": "image", "bbox": null, "status": "partial",
        "image": {"image_path": "...", "vision_description": "...", "ocr_text": "...",
                  "is_decorative": false}}
     ]}
  ],
  "warnings": ["..."], "stats": {...}
}
```

### 三个设计点

1. **按章节分组，不按页分组**：前端结构树要的是"章 → 块"，页码只是块的属性；第一页之前的块进 `title=""` 的"文档开头"节。
2. **`text_preview` 截断（默认 200）**：结构树只做导航，全文仍在 chunk 里；避免一次返回把大文档的全文塞给前端。
3. **表格同时给"结构化 + 检索文本"**：前端既能渲染原表，也能看到"向量化时到底喂了什么"——这是排查"表格答不准"的关键视图。

**为什么不在这里读文件/查库**：视图模型只吃内存 IR，所以能单测；IO 留给 API 层（B10 下半）。

---

## 三、批量评测 CLI

```bash
python -m scripts.eval_parsing \
  --samples data/eval/document_parsing_v2/samples \
  --gold    data/eval/document_parsing_v2/gold \
  --out     logs/parsing_eval.json \
  [--engine legacy|layout] [--limit N] [--strict]
```

行为：

| 场景 | 处理 |
|---|---|
| gold 同名样本缺失 | 记 `skipped`，不中断 |
| gold JSON 损坏 | 记 `skipped`（附异常类型） |
| 解析抛异常 | 记 `skipped` |
| `--strict` 且有跳过 | 退出码 1（可接 CI） |

输出：控制台一张指标表 + `logs/parsing_eval.json`（含 `summary` / `details` / `skipped_items`）。

**指标为空时显示「—（未测）」而不是 0**，与 `evaluator` 的口径一致。

---

## 四、验证

| 用例 | 断言 |
|---|---|
| 视图分组 | 1 个 section、4 个块、tables=1、images=1 |
| 预览截断 | `len(text_preview) == 20`（传 `max_preview=20`） |
| bbox 序列化 | `[10, 12, 200, 32]`（保留 2 位小数） |
| 表格/图片细节 | `row_count`、`retrieval_text` 含 `表头：`、`vision_description` 直出 |
| 文档开头 | 标题前的块进 `title=""` 节，section 计数不把它算作章节 |
| CLI 自洽 | 用"由 IR 生成的 gold"跑 → `cer=0`、`block_type_accuracy=1`、`table_structure=1` |
| CLI 缺样本 | `skipped=1`，原因含"找不到对应样本" |
| CLI 空集 | 退出码 0，报告里 `cer` 为 `null` |

> 注：`test_eval_cli_produces_zero_error_on_self_gold` 用的是"由解析结果反推的 gold"，**只验证 CLI 链路通不通，不构成质量基线**。真实基线必须用人工标注。

---

## 五、没做的部分

| 项 | 原因 |
|---|---|
| `GET /documents/{id}/structure` 等 3 个端点 | 需要查 `document_blocks/tables/images`（要先建表 + 跑迁移） |
| 前端结构预览页面（三 tab） | 依赖上面三个端点；现在做只能对着 mock 写死 |
| 12 类真实样本 + 人工标注 | 需要真实企业文档，不能自造 |
| 真实基线数字 | 与上一条绑定；编数字违背任务书 8.2 |
| knowledge.py 接线 + 版本切换 | 需 MySQL/Milvus 验证 |

---

## 六、累计进度

| 批次 | 状态 |
|---|---|
| B1–B7、B8a、B8b、B9、**B10 上半** | ✅ |
| B8c 接线 + 迁移 | ⏸ 需 MySQL |
| B10 下半：API 端点 + 前端三 tab | ⏸ 需建表（MySQL） |
| 真实样本与基线 | ⏸ 需用户提供文档 |

**累计新增约 4,400 行（测试约 2,100 行），333 条离线测试全绿，现有调用方 0 处改动。**
