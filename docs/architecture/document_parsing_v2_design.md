# 文档解析 v2 设计与改造清单（阶段一交付物 3/4）

> 前置：`document_parsing_v2_audit.md`（现状）、`document_ir_schema.md`（目标结构）。
> 原则：不推倒重写；现有 parsers/splitter/embedder/indexer/caption 全部保留为可用路径。

---

## 一、总体架构（目标态）

```
                  ┌──────────── BaseDocumentParser（统一接口）─────────────┐
上传 → 文件安检 → │ pdf_parser │ docx_parser │ pptx_parser │ image_parser │
                  └───────┬───────────────────────────────────────────────┘
                          ↓ 产出 DocumentIR（唯一契约）
              ┌───────────┴────────────┐
              │ Layout Analysis         │  标题/段落/页眉页脚/多栏阅读顺序
              │ Table Extraction        │  多级表头/合并单元格/跨页续表
              │ OCR (provider 可替换)    │  仅对无文本层区域
              │ Vision (provider 可替换) │  仅对流程图/架构图/统计图
              └───────────┬────────────┘
                          ↓ 补全后的 IR（Validator 通过）
              ┌───────────┴────────────┐
              │ Structure-aware Splitter│  按结构切，表格带表头，图片带章节
              └───────────┬────────────┘
                          ↓ Chunk（保留 block 映射）
              Embedder(bge-m3 不变) → Indexer(Milvus + 新标量字段)
                          ↓
                  引用溯源 / 预览 / 评测
```

**关键点**：IR 是唯一契约。解析器只产出 IR；layout/table/ocr/vision 只**补全** IR；分块只读 IR。

---

## 二、模块改造清单

图例：**保留** = 不动；**扩展** = 在现有文件上加能力；**新增** = 新文件

| 模块 | 处置 | 具体动作 |
|---|---|---|
| `parsers.py`（PDF/DOCX/PPTX/MD/TXT/图片） | **保留 + 拆分** | 保留为 `parsers/legacy.py` 作为兜底；新增 `parsers/{pdf,docx,pptx,image}_parser.py`，统一实现 `BaseDocumentParser` |
| `splitter.py` | **保留核心算法** | `_atomic_units` / `_hard_split` / `_pack_spans` 原样复用；新增 `splitter/structure_splitter.py` 在外层做"按 block 边界切、表格整体切" |
| `embedder.py` | **保留** | 不动 |
| `indexer.py` | **扩展** | Milvus 追加 dynamic 字段 `block_type/section_path/table_id/image_id/parser_version`；写入结构增加对应键；查询保持兼容 |
| `incremental.py` | **扩展** | 增加 `parser_version` / `chunk_strategy_version` 参与"是否需要重算"判断；content_hash 逻辑不变 |
| `caption.py` | **改造为 provider** | 迁到 `vision/provider.py`，保留原函数签名导出，避免调用方改动 |
| `ingest_jobs.py` | **扩展** | 增加 `stage`（file_inspection→…→indexing）、`stage_progress`、`failed_stage`、`retry_count`、`parse_coverage`；现有 status 值保留 |
| `knowledge.py` | **扩展** | 入库前插入 IR 生成与校验；增加"重新解析/重新分块/重新索引"三个入口 |
| `models/document.py` | **扩展** | 新增 3 张表：`document_blocks` / `document_tables` / `document_images`；现有表不动 |
| `config/task_spec.yaml` | **新增段** | `parsing:`（是否开 layout/ocr/vision、provider、并发、超时、上限）+ `chunk_strategy_v2` |
| `api/v1/kb.py` | **扩展** | `GET /documents/{id}/structure`（结构树）、`GET /documents/{id}/tables/{table_id}`、`GET /documents/{id}/images/{image_id}`、`POST /documents/{id}/reparse`；原 `/chunks` 保持不变 |
| 前端 `KbPreviewView` | **扩展** | 增加"结构/表格/图片"三个 tab；原文本预览保留为默认页 |
| 新增 `ir/` | **新增** | `schema.py` / `validator.py` / `serializer.py` / `compat.py`（ParseResult→IR） |
| 新增 `layout/` | **新增** | `analyzer.py`（块分类）、`reading_order.py`（空间排序）、`section_detector.py`（章节路径）、`header_footer.py`（去重） |
| 新增 `ocr/` | **新增** | `base.py`（Provider 接口）、`rapidocr_provider.py`、`service.py`（批处理/限流/超时/置信度） |
| 新增 `tables/` | **新增** | `parser.py`（结构提取）、`continuation.py`（跨页合并）、`serializer.py`（JSON + 检索文本） |
| 新增 `vision/` | **新增** | `base.py`、`provider.py`（DashScope）、`image_analyzer.py`（类型判断+是否值得理解） |
| 新增 `evaluation/` | **新增** | `parsing_metrics.py`（CER/WER/阅读序）、`table_metrics.py`（TEDS）、`layout_metrics.py`（IoU/块分类） |

---

## 三、关键技术选型（每个都要过任务书的 7 问）

### 3.1 PDF 布局与文本

| 问题 | 回答 |
|---|---|
| 解决什么 | 现在只有纯文本流，没有块类型与阅读顺序 |
| 选什么 | **PyMuPDF 的 `get_text("dict")`**（已依赖，含 bbox/字体/字号）+ 自写规则分类 |
| 与现状区别 | 从 `get_text("text")` 升级到 `dict`，拿到 span 级 bbox |
| 是否需要 GPU | 否 |
| 额外成本 | 无（同一依赖） |
| 失败回退 | 退回 `get_text("text")` → 单块 paragraph |
| 如何验证 | 多栏/双栏样本的 Reading Order Accuracy；标题识别准确率 |

**备选**：`unstructured`（已在依赖）——但输出粒度粗、对中文表格支持一般，且引入较重依赖链；先不用，留作对照。

### 3.2 OCR

| 问题 | 回答 |
|---|---|
| 解决什么 | 扫描件/混合件完全无文本 |
| 选什么 | **RapidOCR（onnxruntime）**，本地、CPU 可跑、无外网 |
| 与现状区别 | 新增能力（现在没实现） |
| GPU | 不需要（CPU 可接受） |
| 成本 | 计算成本为主；无 API 费用 |
| 失败回退 | 单页 OCR 失败 → 该页标 `failed`，文档整体 `partial`，其余页正常入库 |
| 如何验证 | CER / WER + 低置信度比例 |

**为什么不用 PaddleOCR**：Paddle 依赖重、安装成本高；RapidOCR 已在依赖中且是 onnxruntime 版，部署最轻。若要更高精度，Provider 接口允许切换。

### 3.3 表格抽取

| 问题 | 回答 |
|---|---|
| 解决什么 | 表格被压平、被切断、合并单元格丢失 |
| 选什么 | 分两路：**文本型 PDF 用"线框/文本坐标聚类"自研**（PyMuPDF 提供 drawings + 文本坐标）；DOCX/PPTX 用原生对象（`python-docx` 的 `_tc` 网格、`python-pptx` 的 `table`） |
| 与现状区别 | 从"整表转 Markdown 塞进段落"升级为"结构化 cells + 检索文本双输出" |
| GPU | 否 |
| 成本 | 无 |
| 失败回退 | 结构化失败 → 保留当前 Markdown 表示 + 标 `structure_confidence` 低 |
| 如何验证 | TEDS + Cell Content Accuracy + 行列结构准确率 |

**为什么不上深度学习表格模型（如 Table Transformer）**：需要 GPU 与模型权重，收益主要在扫描件；先用"文本型精确 + 扫描件走 OCR 后按坐标聚类"覆盖 80% 场景。

### 3.4 视觉理解

| 问题 | 回答 |
|---|---|
| 解决什么 | 流程图/架构图/统计图只有一句泛泛描述 |
| 选什么 | 沿用 DashScope `qwen3-vl-plus`，改造成 Provider；增加**图片类型预判**（装饰图跳过） |
| 与现状区别 | 现在全图都调、串行、无缓存、无版本记录 |
| GPU | 否（云 API） |
| 成本 | 按次计费 → 用 hash 缓存 + 装饰图跳过 + 单文档上限控制 |
| 失败回退 | 保留 OCR 文本，描述留空，标 `partial` |
| 如何验证 | Caption Relevance / 关键实体覆盖 / 关系准确率（人工小样本） |

### 3.5 结构感知分块

| 问题 | 回答 |
|---|---|
| 解决什么 | 表格被切断、标题与正文分离、图片丢章节 |
| 选什么 | **外层按 block 边界切**（表整体、图整体、标题+下属段落），**内层复用现有句子打包**处理超长文本 |
| 与现状区别 | 现在直接从一个大字符串切；改为以 IR block 为最小单元 |
| GPU | 否 |
| 成本 | 无 |
| 失败回退 | 结构缺失时回退现有 `split_parent_child` |
| 如何验证 | "表格 100% 不被拆散"（硬断言）+ 原有评测六指标不下降 |

---

## 四、数据与迁移策略（最需要先定）

### 4.1 影子写入 + 版本切换（任务书 9.3）

```
1) 新解析产出的 chunk 写入 Milvus 时带 version = max(version)+1（当前恒为 1）
2) 写入完成后跑一致性校验：
   - MySQL chunk 数 == Milvus 向量数（按 doc_id + version）
   - 抽样 10 条做 dense 回查，确认可召回
3) 校验通过 → 把 documents.active_version 指向新版本
4) 校验失败 → 保留旧版本，新版本标 invalid，不删除任何旧数据
5) 旧版本由后台任务延迟清理（可配置保留 N 天）
```

**收益**：任何一步失败都不会让用户搜不到内容；也让"新旧对照实验"变得可能（同一份文件两个版本同时可查）。

### 4.2 三张新表（与现有表解耦）

```sql
document_blocks(block_id PK, doc_id, version, page_no, block_type,
                section_path VARCHAR(512), bbox_json JSON,
                reading_order INT, extraction_status VARCHAR(16), confidence FLOAT)
document_tables(table_id PK, doc_id, version, page_no, caption,
                headers_json JSON, rows_json JSON, merged_json JSON,
                continuation_id VARCHAR(128), structure_confidence FLOAT)
document_images(image_id PK, doc_id, version, page_no, image_path, image_hash,
                ocr_text TEXT, ocr_confidence FLOAT, vision_desc TEXT,
                vision_model VARCHAR(64), is_decorative BOOL, status VARCHAR(16))
```

迁移用 Alembic（新增表，不改旧表）→ 天然可回滚。

### 4.3 Milvus 字段

- 只用 `enable_dynamic_field=True` **追加** 新键，不重建集合；
- 只有确认要用于过滤的字段（`block_type`）才建 INVERTED 索引；
- 老向量不带新字段 → 查询时按 `block_type` 过滤需容忍缺失（`== null` 视为 paragraph）。

---

## 五、开发批次（对齐任务书第十一章）

| 批次 | 内容 | 完成标志 | 回归 |
|---|---|---|---|
| B1 | 代码审计 + 4 份文档（本次） | 文档评审通过 | — |
| B2 | IR 结构 + Validator + Serializer + `compat.py` 适配层 | 旧 ParseResult 能转 IR，330 测试全绿 | 全量 |
| B3 | PDF：`get_text("dict")` + 块分类 + 阅读顺序 + 页眉页脚去重 | 多栏样本阅读序正确 | 全量 |
| B4 | OCR Provider + 扫描/混合 PDF 分流 + 置信度与失败标记 | 扫描件能出文本，失败页可定位 | 全量 + 新增 |
| B5 | 表格：结构抽取 + 合并单元格 + 跨页续表 + 检索文本序列化 | 表格 TEDS 有基线，分块不拆表 | 全量 + 新增 |
| B6 | DOCX/PPTX 结构增强（层级/合并/嵌套/bbox/备注） | 章节路径可还原 | 全量 |
| B7 | 图片：落盘 + hash + 类型预判 + vision provider 改造 | 装饰图跳过率可量化 | 全量 |
| B8 | 结构感知分块 + 索引字段扩展 + 版本切换 | 表格不被拆散；新旧对照可跑 | 全量 |
| B9 | 前端结构预览（结构/表格/图片三 tab） | 能人工检查解析质量 | 前端测试 |
| B10 | 评测集 + 指标 + 性能报告 + 回归交付 | 报告齐备 | 全量 + 专项 |

**每批必须产出**：修改清单、针对性测试、回归结果、本批报告、未解决 P0/P1 清单（有 P0 不许进下一批）。

---

## 六、风险与控制

| 风险 | 触发条件 | 控制 |
|---|---|---|
| 分块结果与旧版差异过大 | 结构切块改变边界 | 允许差异，但六项检索指标不得下降；提供开关 `chunk_strategy: legacy/v2` |
| IR 体积过大 | 长文档 + 多图 | IR 存文件不存库；block 级只存必要字段 |
| OCR 拖慢入库 | 扫描件多 | 页级并行 + 单页超时 + 整文档时限；超时标 partial |
| 视觉成本失控 | 图多 | hash 缓存 + 装饰图跳过 + 单文档上限 + 成本计数 |
| 语义漂移 | 表格检索文本改写后与原文不一致 | 检索文本单独字段，`text` 永远是原文 |
| 迁移失败 | 版本切换中断 | 影子写入 + 切换前校验 + 旧版本延迟清理 |

---

## 七、明确不做（避免范围蔓延）

1. 不做在线多人协作编辑（只做分块级编辑，维持现状）。
2. 不做 PDF 的原样渲染阅读器（前端用预览图 + 结构化视图）。
3. 不做跨文档知识图谱（章节关系只做到 `section_path`）。
4. 不换 embedding 模型、不换向量库、不改检索链路参数。
5. 不为"支持更多格式"而引入重型转换链（如 Office→PDF→解析）。
