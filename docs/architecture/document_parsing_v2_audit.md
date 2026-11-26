# 文档解析 v2 现状审计（阶段一交付物 1/4）

> 审计对象：`backend/app/services/ingest/` 及其上下游（`ingest_jobs` / `knowledge` / `retrieve` / `models` / Milvus schema / `config/task_spec.yaml` / 测试）。
> 结论口径：只写代码里能看到的，不写"应该怎样"。
> 审计日期：2026-11-21

---

## 一、结论摘要（先看这五条）

| # | 结论 | 严重度 |
|---|---|---|
| 1 | **PDF 只做纯文本抽取**（PyMuPDF `get_text("text")`），无 bbox、无字号、无标题层级、无阅读顺序 | P0 |
| 2 | **扫描件与文本型 PDF 不做区分**：扫描件会得到 page_count 但 0 个文本块，任务仍然"成功" → **假成功** | P0 |
| 3 | **表格在分块阶段会被切断**：表格 markdown 行不含句末标点，被当作超长"句子"二分切；DOCX 表格还与正文同块 | P0 |
| 4 | **OCR 未实现**：`rapidocr-onnxruntime` 在依赖里但全仓库无引用 | P1 |
| 5 | **图片本体不落盘**：内嵌图片只在内存 `image_bytes` 里过一遍，最终只留 caption 文本；无 image 表、无 hash、无复用 | P1 |

---

## 二、逐条回答任务书的 12 个问题

### Q1 PDF 使用什么解析方式？

PyMuPDF（`import fitz`）+ `page.get_text("text")` 逐页取纯文本。

```python
# parsers.py:94-107
with fitz.open(path) as doc:
    for index, page in enumerate(doc, start=1):
        text = _normalize(page.get_text("text"))
        if text:
            result.blocks.append(ParsedBlock(text=text, page_no=index))
        images = page.get_images(full=True)   # 仅抽图，不做布局
```

**含义**：拿到的是"按 PDF 内容流顺序拼起来的字符串"，不是版面元素。

### Q2 能否提取页码、坐标、标题、段落？

| 项 | 现状 | 证据 |
|---|---|---|
| 页码 | ✅ 有（逐页 block） | `page_no=index` |
| 坐标 bbox | ❌ 无 | `ParsedBlock` 无 bbox 字段（`schemas/document.py`） |
| 标题层级 | ❌ 无（PDF 路径） | 未读字号/字体，`level` 仅 Markdown 解析时写 |
| 段落 | ⚠️ 名义上有：每页一个 block，实际是"整页文本" | 一页一个 `ParsedBlock` |

**结论**：PDF 侧的"段落"是假的，页内所有文字被拼成一个块。

### Q3 是否区分扫描版与文本型 PDF？

**不区分。** 判断逻辑只有一句 `if text:`——文本层为空就不产 block，**不报错、不告警、不降级**。

后果：
- 纯扫描件 → `page_count` 正常、`blocks` 为空 → 后续分块产出 0 个 chunk → 文档"入库成功但搜不到"，用户以为解析成功了。
- 混合型 PDF → 有文本的页正常，扫描页静默丢失。

### Q4 DOCX 表格是否保留行列关系？

**部分保留，且会被后续流程破坏。**

```python
# parsers.py:132-145  表格 -> Markdown
for row in table.rows:
    rows.append([_normalize(cell.text) for cell in row.cells])
```

| 能力 | 现状 |
|---|---|
| 行列文本 | ✅ 保留 |
| 合并单元格 | ❌ `python-docx` 的 `row.cells` 会把合并区域重复展开，**rowspan/colspan 信息丢失** |
| 嵌套表格 | ❌ 未处理（只遍历顶层 `document.tables`） |
| 表头识别 | ❌ 只是把第一行当表头 |
| 表格标题/脚注 | ❌ 未关联 |
| 表格与正文分离 | ❌ 表格被 `buffer.append()` 进同一个 block（`parsers.py:165-169`） |

### Q5 PPTX 能否提取每页文本框、图片及位置？

**只有文本和图片，没有位置。**

```python
# parsers.py:116-128
for shape in slide.shapes:
    if shape.has_text_frame: parts.append(text)
    if getattr(shape, "has_table", False): parts.append(_table_to_markdown(...))
    if shape.shape_type == 13: _append_pptx_picture(...)
```

| 能力 | 现状 |
|---|---|
| 页面结构 | ✅ 按 slide 分块（一页一个 block） |
| 文本框 / 图片 | ✅ 抽取 |
| bbox / 位置 | ❌ 完全未取 |
| shape_type 分类 | ❌ 只判了 `==13`（图片） |
| 表格 | ⚠️ 转 Markdown 后拼进同一段文本 |
| 图表 chart | ❌ 未处理（会落成图片或直接丢） |
| 备注 notes | ❌ 未读 |
| 阅读顺序 | ❌ 按 `slide.shapes` 迭代顺序（近似 z-order，非视觉顺序） |

### Q6 图片 caption 如何生成？

`caption.py`：DashScope OpenAI 兼容端点，默认 `qwen3-vl-plus`。

| 项 | 值 | 证据 |
|---|---|---|
| 模型 | `qwen3-vl-plus`（可用 `LLM__VISION_MODEL` 覆盖） | `caption.py:20` |
| Prompt | 要求提取文字/数字/标题/结论，≤200 字 | `caption.py:22-28` |
| 上限 | 每次入库最多 20 张 | `enrich_images(max_images=20)` |
| 超时/重试 | 30 s / `max_retries=1` | `caption.py:41-46` |
| 结果写回 | `block.text = "【图片描述】" + caption` | `caption.py:140` |
| 失败处理 | 只加 `warnings`，不阻断入库 ✅ | `caption.py` 全篇 |

**三个缺口**：
1. **没有 OCR**，图中文字靠视觉模型"读"，准确率不可控且无置信度；
2. 描述与原文**混在同一 `text` 字段**，无法区分"文档事实"与"模型生成"（任务书 6.2 明确禁止）；
3. 无成本记录、无模型版本记录、无缓存（同图重复调用）。

### Q7 OCR 是否实现，用什么引擎？

**未实现。** `pyproject.toml:194` 有 `rapidocr-onnxruntime==1.2.3`，但 `backend/` 下没有任何引用（全仓库 grep `rapidocr` 只命中依赖声明）。`caption.py` 文档串里提到 OCR 只是注释。

### Q8 当前分块是否会破坏表格结构？

**会，而且是必然的。**

```python
# splitter.py:15
_SENTENCE_ENDINGS = "。！？；!?;\n"
```

- 表格行的 Markdown 是 `| 普通员工 | 300元 | 部门审批 |`，**不以任何句末标点结尾**，因此在 `_atomic_units` 里会被当作一个超长"句子"；
- 超过 `child_size` 时进入 `_hard_split`，**按字符二分**切断（`splitter.py:44-60`）——切点可以落在单元格中间；
- DOCX 因为表格与正文同 block，整个文档可能只有 1 个 block，表格行与正文一起参与打包。

**没有 table-aware 分块，也没有"表格必须携带表头"的任何实现。**

### Q9 chunk_id / parent_id 如何生成？

```python
# splitter.py:165 / 193
parent_id = f"{doc_id}#p{parent_index}"
chunk_id  = f"{parent_id}c{child_index}"
```

**序号型 ID，与内容无关。** 后果：
- 前面插入一段文字 → 后面所有 parent/child 序号平移 → 增量 diff 失效（content_hash 变了但 ID 全变），等于全量重写；
- 无法做"同一位置的内容版本对比"。

### Q10 增量更新如何处理解析结果变化？

`incremental.py`：**块级 content_hash（空白归一化 + sha256）做集合 diff**。

| 情况 | 行为 |
|---|---|
| 新块 hash 不在已有集合 | 写入 |
| hash 已存在 | 跳过 |
| 已有 hash 不在新集合 | 删除（`to_delete_hashes`） |

**缺口**：
- 不感知**解析器版本**变化（升级 PDF 解析后，内容变但 hash 若相同则不会重解析）；
- 不感知**分块策略**变化（chunk_size 改了但文本 hash 可能不变）；
- **无页面级增量**；
- 依赖 ID 稳定，而 ID 是序号型（见 Q9），两者互相拖累。

### Q11 MySQL 与 Milvus 是否存在字段映射缺口？

**存在，且缺口集中在"结构"上。**

Milvus 现有 17 个字段（`indexer.py:44-62`）：
`chunk_id / doc_id / kb_id / doc_type / doc_date / chunk_type / parent_id / text / page_no / char_start / char_end / tenant_id / dept / level / version / content_hash / dense / sparse`

MySQL `parent_chunks`（`models/document.py:17-37`）：
`parent_id / doc_id / kb_id / text / page_no / char_start / char_end / token_count / tenant_id / dept / level / version / created_at`

| v2 需要 | 现状 |
|---|---|
| `block_type`（table/image/title…） | ❌ 无（Milvus 只有 `chunk_type` = parent/child） |
| `section_path`（章节路径） | ❌ 无 |
| `table_id` / `image_id` | ❌ 无 |
| `bbox` | ❌ 无 |
| `parser_version` | ❌ 无 |
| `source_location`（原始元素定位） | ❌ 无（只有 char_start/end，且父块恒为 0..len） |
| 图片元数据表 | ❌ **无 image 表**，图片仅以 caption 文本进 `text` |

### Q12 现有文档预览 API 能否支持新结构？

`GET /documents/{id}/chunks` 返回分块列表（`text` / `page_no` / 类型），前端 `KbPreviewView` 只渲染文本。

**不支持**：无章节树、无表格 JSON 视图、无图片展示、无 OCR/视觉描述分区、无解析置信度、无失败页标记。

---

## 三、审计中新发现的问题（任务书未点名，但会影响 v2）

| # | 问题 | 位置 | 影响 |
|---|---|---|---|
| 1 | **DOCX 的 `page_no` 恒为 1，Markdown 的 `page_no` 是按 section 递增虚构的** | `parsers.py:152,208-216` | 违反任务书"不得虚构 page_no"；引用页码不可信 |
| 2 | 解析器无 `parser_name` / `parser_version` 记录 | `ParseResult` 无此字段 | 无法判断"解析器升级后要不要重解析" |
| 3 | 文件类型只校验后缀 | `detect_doc_type()` | 改后缀即可绕过；无 magic bytes 校验 |
| 4 | 无文件大小 / 页数 / 解压体积上限 | 解析入口 | ZIP bomb、超大 PDF 可能拖死 worker |
| 5 | 图片抽取上限 40 张后**静默截断**（只加 warning） | `parsers.py:21-22` | 图多的文档会漏图，且用户不易察觉 |
| 6 | 视觉调用**串行**、无并发、无限流 | `enrich_images()` | 20 张图 = 20 次串行调用，单文档可拖到分钟级 |
| 7 | 入库任务状态只有 `pending/running/done/failed/partial` | `ingest_jobs.py` | 无阶段进度，失败无法定位到"哪一步" |
| 8 | 块无 `block_type`，图片块最终变成普通文本块 | `splitter` 只用 `block.text` | 检索时无法按类型过滤/加权 |

---

## 四、与任务书目标的差距清单（按优先级）

| 优先级 | 差距 | 对应任务书章节 |
|---|---|---|
| **P0** | 扫描件/混合型 PDF 未被识别与处理 | 5.1 |
| **P0** | 表格结构与跨页表格未保留，分块会切断表格 | 4.2 / 5.6 / 6.1 |
| **P0** | 无 Document IR，解析结果只有 `text + page_no` | 四章 |
| **P0** | 分块纯按标点/长度，无结构感知 | 6.1 |
| **P1** | 无 Layout Analysis（标题/页眉页脚/多栏阅读顺序） | 5.2 |
| **P1** | 无 OCR（依赖装了但没接） | 5.3 |
| **P1** | PPTX/DOCX 无 bbox、无层级、无合并单元格 | 5.4 / 5.5 |
| **P1** | 图片不落盘、无 hash、无类型判断、描述与事实混同 | 4.3 / 5.7 / 6.2 |
| **P1** | 引用无法定位到表格/图片/坐标 | 6.4 |
| **P2** | 无解析质量评测（无 TEDS/IoU/CER 任何一项） | 八章 |
| **P2** | 任务无阶段状态、无断点恢复 | 9.1 |
| **P2** | 前端无结构预览与反馈 | 七章 |

---

## 五、现有可复用的资产（v2 不要重写）

| 资产 | 复用方式 |
|---|---|
| `parsers.py` 的格式分发与图片抽取 | 保留，作为 v2 parser 的"文本兜底"路径 |
| `splitter.py` 的**句子级原子单元 + 二进制二分**算法 | 保留，作为结构切块后的**二次切分**工具（防止超长块） |
| Parent-Child 与 `parent_id` 回溯链路 | 保留（默认 300/60/1200 不变） |
| `indexer.py` 的 Milvus 建表/写入/删除/查询 | 保留，**只用 `enable_dynamic_field=True` 追加新标量字段**，不改已有字段 |
| `incremental.py` 的 content_hash diff | 保留，**在其上增加 parser_version / chunk_strategy_version 两个维度** |
| `caption.py` 的视觉调用与失败回退 | 保留，改造为 `vision/provider.py` 的一个实现 |
| `embedder.py`（bge-m3 双向量） | 完全不动 |
| `ingest_jobs` 状态机 | 保留，追加阶段字段而非替换状态 |
| 330 个测试 | 作为回归基线 |

---

## 六、风险与对策（v2 实施前必须确认）

| 风险 | 说明 | 对策 |
|---|---|---|
| **Milvus schema 变更不可逆** | 加字段可以用 dynamic field，但建索引/改类型需重建集合 | 新字段走 dynamic field；只在确认需要过滤/排序时才建索引 |
| **chunk_id 变更会触发全量重写** | 若 v2 改用内容派生 ID，老数据 ID 对不上 | 采用"影子写入 + 版本切换"（任务书 9.3）：新集合/新 version 写入并校验后再切读 |
| **OCR / 视觉模型是外部依赖** | 挂了不能阻断入库 | 每层独立 try + 降级到"纯文本解析"，并在结果里标 `degraded` |
| **解析耗时上升** | layout + OCR + 视觉会显著变慢 | 分阶段计时 + 允许"快速模式"（跳过视觉） |
| **评测集需要人工标注** | 12 类文档 × 多样本，标注成本高 | 先从现有 `kb_corpus` 与 `calib_corpus` 里挑，逐步补 |
| **不要为了名词加依赖** | unstructured/rapidocr 已在依赖里但没用 | 每个新依赖必须过任务书第十三章的 7 问 |

---

## 七、审计结论

1. **现有链路是"文本级 RAG"，不是"文档级 RAG"**：文本能进、表格会碎、图只剩一句描述、扫描件静默失败。
2. **v2 的最小可行切口是 Document IR**：没有 IR，layout/table/vision 三个能力无处落脚；有了 IR，其余模块都是"往 IR 里填东西"。
3. **最大风险不在技术，在数据迁移**：chunk_id 与 Milvus schema 一动，历史库要么重建要么影子切换，必须先定策略再写代码。
4. **可以在不破坏现有功能的前提下渐进升级**：parsers 保持为兜底路径、splitter 的二分算法复用、indexer 用 dynamic field 加字段、ingest_jobs 加阶段字段——这四点让"禁止推倒重写"可落地。

---

## 附：本次审计的代码坐标（便于复核）

| 主题 | 文件:行 |
|---|---|
| PDF 解析 | `services/ingest/parsers.py:94-107` |
| DOCX 解析 | `parsers.py:148-182` |
| PPTX 解析 | `parsers.py:110-129` |
| 表格转 Markdown | `parsers.py:132-145` |
| 图片抽取上限 | `parsers.py:21-22, 33-51` |
| 分块算法 | `services/ingest/splitter.py:29-101` |
| 父子 ID 生成 | `splitter.py:165, 193` |
| 增量 diff | `services/ingest/incremental.py:33-47` |
| Milvus 字段 | `services/ingest/indexer.py:44-62` |
| 视觉描述 | `services/ingest/caption.py:20-28, 99-144` |
| 解析数据结构 | `schemas/document.py:11-40` |
| 分块表字段 | `models/document.py:17-37` |
| 任务状态 | `services/ingest_jobs.py:59,149,164-168` |
