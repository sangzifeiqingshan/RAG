# B6 完成报告：DOCX/PPTX 结构化 + 统一解析入口

> 日期：2026-11-21 ｜ 对应任务书：5.4 / 5.5（DOCX/PPTX）、第十章模块划分、B6
> 结论：**完成**。三个结构化解析器 + 注册表 + 回退链路，9 条新测试，离线回归 280 passed。

---

## 一、交付清单

| 文件 | 行数 | 职责 |
|---|---|---|
| `services/ingest/docx_layout/parser.py` | 246 | 按文档流解析：标题层级 / 列表 / 表格 / 图片 / 页眉页脚 |
| `services/ingest/pptx_layout/parser.py` | 300 | 按 slide 解析：标题 / 文本 / 表格 / 图表 / 图片 / 备注 + bbox |
| `services/ingest/parser_registry.py` | 138 | `BaseDocumentParser` 协议 + 注册表 + `parse_to_ir` + legacy 回退 |
| `services/ingest/tables/docx_tables.py`（改） | +35 | 抽出 `build_table_block()`，支持按文档流位置建表 |
| `tests/test_parsers_v2.py` | 210 | 9 条：层级/顺序/页眉/pptx 形状与备注/注册表/回退 |

---

## 二、DOCX：三个"旧版做不到"的点

| 能力 | 旧版 | 现在 |
|---|---|---|
| 标题层级 | 只用来"截断缓冲"，级别丢失 | `title` 块 + `level` + `section_path`（二级标题落在 `["差旅管理制度"]` 下） |
| 表格位置 | 全部追加到末尾 | 按 `w:p` / `w:tbl` 在 body 中的**真实顺序**插入 |
| 列表 | 与正文混在一起 | `w:numPr` 或样式名判为 `list`，单独成块 |
| 页眉页脚 | 完全没读 | 按文本去重后保留一次，标 `repeated`，不重复进库 |
| 分页 | 所有块 `page_no=1`（虚构） | `page_no=None` + `page_reason=no_real_pagination` |

---

## 三、PPTX：形状级结构

| 能力 | 实现 |
|---|---|
| bbox | `shape.left/top/width/height`（EMU → pt），缺失则为 `None` |
| 类型 | title / paragraph / list / table / figure(chart) / image |
| 阅读顺序 | 按 `(top, left)` 排序，页内 1..N |
| 表格 | 结构化 `TableBlock`（`structure_confidence=0.75`，PPT 单元格合并不可靠） |
| 图表 | 记为 `figure`，文本写图表类型，避免把图表当正文 |
| 备注 | `notes_slide.notes_text_frame` 单独成块，`metadata.notes=true` |
| 页内章节 | 非标题块统一带 `section_path=[本页标题]` |

**踩到的一个坑**：`slide.shapes.title` 每次调用返回新对象，`shape is title_shape` 永远为假 → 标题识别失效。改用 `shape_id` 比对。

---

## 四、统一入口与回退

```
parse_to_ir(path, document_id, engine="layout")
├── pdf  → pdf_layout.parse_pdf_layout(ocr_service=..., options=...)
├── docx → docx_layout.parse_docx_layout(image_sink=...)
├── pptx → pptx_layout.parse_pptx_layout(image_sink=...)
├── md/txt/image → legacy（不是失败，是没有结构化解析器）
└── 结构化解析抛异常 → legacy 回退 + warnings 写明原因 + stats.layout_fallback=1
```

**设计原则**：一次解析失败不能变整篇入库失败。回退是显式的（有 warning、有计数），不是静默。

---

## 五、验证

| 项 | 结果 |
|---|---|
| 新增测试 | **9 passed** |
| 离线回归（28 个文件） | **280 passed** |
| ruff | All checks passed |
| 现有调用方改动 | 0 处（`knowledge.py` 仍走旧 `parsers.parse_document`） |

**测试覆盖**：
- DOCX 二级标题的 `section_path`、表格在标题之后、列表成块、页眉只出现一次、页码不伪造
- PPTX 标题/表格/图片 bbox/备注、图片无 sink 时 `partial`
- 注册表版本号、md 走 legacy、强制 legacy 引擎、解析器崩溃后回退、未知引擎报错

---

## 六、与设计文档的偏差（累计）

| # | 设计写法 | 实际 | 原因 |
|---|---|---|---|
| 1 | `parsers/{base,pdf_parser,…}` | `pdf_layout/` `docx_layout/` `pptx_layout/` | 现有 `parsers.py` 同名会冲突 |
| 2 | `BaseDocumentParser` 在 B2 定义 | B6 才定义（`parser_registry.py`） | 有了 3 个实现再抽象，避免过早设计 |
| 3 | 表格为 IR 顶层对象 | `block.metadata["table"]` | 沿用 B2 定稿结构 |
| 4 | 配置开关 `parsing.engine` | 未加 | 尚未接线入库流程，B8 与 pipeline 一起加，避免空配置误导 |

---

## 七、已知限制（B7/B8 处理）

| 限制 | 归属 |
|---|---|
| 图片仍未真正落盘（需要调用方传 `image_sink`） | B7 |
| 图片只存路径+hash，未做装饰图识别/视觉描述改造 | B7 |
| PPTX 组合形状（group）未递归 | B7/B8 |
| DOCX 图片位置不可靠，统一放末尾 | 已知限制，靠 `source_location.position=unreliable` 标注 |
| 尚无 `parsing.engine` 配置与入库接线 | B8 |

---

## 八、下一批（B7）范围

1. **图片内容寻址存储**：`data/images/{hash[:2]}/{hash}.{ext}`，同图只落一次；
2. **装饰图判定**：尺寸过小 / 纯色占比高 / 与正文无关联 → 跳过视觉理解，省成本；
3. **vision provider 改造**：沿用 `qwen3-vl-plus`，加超时/重试/限流/成本计数/模型版本记录；
4. **OCR 与视觉描述分离**：`ocr_text` 与 `vision_description` 各自字段，禁止写回 `text`；
5. 回归：280 + 新增图片/视觉测试。
