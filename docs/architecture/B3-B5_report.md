# B3–B5 完成报告：PDF 布局 / OCR / 表格结构

> 日期：2026-11-21 ｜ 对应任务书：5.1–5.3（PDF+OCR）、5.6（表格）、第十一章 B3–B5
> 结论：**三批完成**，新增 27 条测试，离线回归 271 passed，ruff 全绿，未改动任何现有调用方。

---

## 一、交付清单

| 批次 | 模块 | 文件 | 行数 |
|---|---|---|---|
| **B3** | PDF 布局 | `services/ingest/pdf_layout/{__init__,lines,parser}.py` | 105 / 232 / 372 |
| **B4** | OCR | `services/ingest/ocr/{__init__,base,rapidocr_provider,service}.py` | 24 / 47 / 79 / 118 |
| **B5** | 表格 | `services/ingest/tables/{__init__,serializer,docx_tables,pdf_tables}.py` | 11 / 56 / 132 / 92 |
| 测试 | — | `tests/test_pdf_layout.py`(12) / `test_ocr.py`(8) / `test_tables.py`(7) | 404 |

---

## 二、B3：PDF 布局解析

**做了什么**

| 能力 | 实现 |
|---|---|
| 行级坐标 | `get_text("dict")` → span 聚合为行，保留 bbox / 字号 / 是否粗体 |
| 块分类 | 规则法：位置判页眉页脚、字号比例判标题、正则判列表（`• - 1. 1、 ①`） |
| 阅读顺序 | 栏检测（中线不被跨越 + 左右各 ≥3 行）→ 双栏先左后右；单栏按 y→x |
| 段落合并 | 同栏且行距 ≤ 行高 1.6 倍的连续行合并为一个段落块 |
| 章节路径 | 标题按字号排名分 1–3 级，维护 `section_path` 栈 |
| 页眉页脚去重 | 跨页重复（数字归一化后比较）或纯页码行丢弃，其余保留为 `header/footer` 块 |
| 安全 | 校验 `%PDF-` magic bytes，后缀伪装直接拒绝 |

**验证**：单栏/双栏/标题层级/页眉页脚去重/图片块/非 PDF 拒绝，共 12 条。

---

## 三、B4：OCR 与扫描页分流

**设计**

```
Provider（窄契约：图片 → 文本行 + 置信度）
  └─ RapidOcrProvider（本地 onnxruntime，懒加载）
        ↑
OcrService（并发池 / 超时 / 重试 / 像素→pt 坐标回缩）
        ↑
pdf_layout：文本字符数 < 20 的页 → OCR；失败只做降级，不阻断整篇
```

**关键行为**

| 场景 | 行为 |
|---|---|
| 未启用 OCR | 页级 warning + `stats.scanned_pages_without_ocr`，文档仍返回 |
| 引擎不可用 | 同上，并说明"OCR 引擎不可用" |
| OCR 超时/异常 | 捕获后降级；`retries=1` 默认重试一次 |
| 识别成功 | 段落块带 `source_location.ocr=true`、`ocr_confidence`、`page_no`、bbox |
| 低置信度 | 行级统计进 `stats.ocr_low_confidence_lines`；块 `extraction_status=partial` |

**验证**：服务超时/重试/低置信度、扫描页有无 OCR、引擎不可用、混合 PDF 只 OCR 第二页，共 8 条。

---

## 四、B5：表格结构

**三件事**

1. **DOCX**：直接读 OOXML `tr/tc`，还原 `gridSpan`（跨列）与 `vMerge`（跨行），产出 `cells` + `merged_cells`；`structure_confidence=0.9`。
2. **PDF**：`page.find_tables()`，首行作表头，`structure_confidence=0.7`（PDF 无法可靠还原合并单元格，如实下调）。
3. **检索文本**：`表格主题 / 所属章节 / 表头 / 每行一句`，与结构化 JSON 双输出——原文 `text` 不被改写。

**接入方式**：`LayoutOptions.extract_tables`（默认 True）。抽取后会**删掉落进表格框内的段落块**，避免同一段内容既当表格又当正文；`extract_tables=False` 可完全回到旧行为。

**验证**：序列化格式、DOCX 普通表/合并单元格、PDF 线框表、解析器产出 table 块且去重、可关闭开关，共 7 条。

---

## 五、验证结果

| 项 | 结果 |
|---|---|
| 新增测试 | **27 passed** |
| 离线回归（27 个测试文件） | **271 passed** |
| ruff | All checks passed |
| 现有调用方改动 | **0 处**（新模块未被 `knowledge.py` / `ingest_jobs.py` 引用） |

---

## 六、与设计文档的两处偏差（需记录）

| 设计文档写法 | 实际做法 | 原因 |
|---|---|---|
| `services/ingest/parsers/{base,pdf_parser,…}.py` | `services/ingest/pdf_layout/`、`ocr/`、`tables/` | 现有 `parsers.py` 是单文件模块，同名建包会冲突；统一 `BaseDocumentParser` 推迟到 B6（有第二个解析器实现时再抽象） |
| 表格以 `TableBlock` 作为 IR 顶层对象 | 挂在 `DocumentBlock.metadata["table"]` | 与 B2 已定稿的 IR 保持一致，避免二次改结构 |

---

## 七、已知限制（B6/B7 处理）

| 限制 | 影响 | 归属 |
|---|---|---|
| 表格块 `reading_order=0`（追加在页尾） | 表格在阅读流中的位置不精确 | B8（与结构分块一起排序） |
| PDF 合并单元格无法还原 | 复杂表结构置信度只有 0.7 | B5 后续 / 人工反馈 |
| 跨页表格未合并 | 长表被拆成两个 table | B5 后续（`continuation_id` 已留字段） |
| RapidOCR 首次调用要加载模型 | 首次入库慢（后续走缓存） | B9 性能阶段 |
| OCR 只做"整页"粒度 | 图文混排页会把文字和图一起 OCR | B6/B7 结合图片区域再细分 |

---

## 八、下一批（B6）范围

1. DOCX：标题级别、多级章节、列表编号、页眉页脚、图片与段落关联 → 产出 IR；
2. PPTX：`slide_no / shape_id / shape_type / bbox / 图表 / 备注 / reading_order`；
3. 抽出 `BaseDocumentParser` 与 parser registry，把 pdf_layout / docx / pptx 统一到同一接口；
4. 保持 `parsers.py` 作为 legacy 兜底，配置开关切换；
5. 回归：离线 271 + 新增结构化测试。
