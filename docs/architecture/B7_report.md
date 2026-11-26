# B7 完成报告：图片存储 / 装饰图判定 / 视觉 Provider

> 日期：2026-11-21 ｜ 对应任务书：4.3（图片对象）、5.7（图片与多模态）、B7
> 结论：**完成**。14 条新测试，离线回归 **294 passed**，ruff 全绿。

---

## 一、交付清单

| 文件 | 行数 | 职责 |
|---|---|---|
| `services/ingest/images/store.py` | 86 | 内容寻址存储（`{root}/{hash[:2]}/{hash}.{ext}`）+ `sink()` |
| `services/ingest/images/analyzer.py` | 66 | 装饰图判定（尺寸/字节/灰度标准差），不调模型 |
| `services/ingest/vision/base.py` | 24 | `VisionProvider` 协议 + `VisionResult` |
| `services/ingest/vision/cache.py` | 66 | 按图片 hash 的 JSON 缓存（跨文档复用） |
| `services/ingest/vision/qwen_provider.py` | 96 | qwen3-vl-plus，`max_retries=0`（重试归 service） |
| `services/ingest/vision/service.py` | 121 | 缓存优先 + 超时 + 重试 + 单文档预算 + 统计 |
| `services/ingest/vision/enrich.py` | 84 | 把描述写回 `image.vision_description`，**不碰 `text`** |
| `tests/test_images_vision.py` | 258 | 14 条 |

---

## 二、四个关键设计

### 2.1 内容寻址 = 天然去重

同一张图在两份文档里出现，只落一次盘；`store.stats` 区分 `saved` / `reused`。
写入先落 `.tmp` 再 `replace`，避免半截文件被后续当成有效图片。

### 2.2 装饰图判定在"调模型"之前

| 判据 | 阈值 | 理由 |
|---|---|---|
| 最小边 | 48 px | 图标级碎片 |
| 字节数 | 1024 | 几乎空白 |
| 灰度标准差 | < 6.0 | 纯色底/分割线/空白块 |

**降采样到 256 以内再算统计**，避免大图统计本身变慢。判定失败（无法解码 / 无 Pillow）一律**按非装饰处理**——宁可多花一次调用，也不静默丢内容。

### 2.3 视觉结果只进 `vision_description`

| 字段 | 内容 |
|---|---|
| `block.text` | 原文（图片块为空）——**永不写入描述** |
| `image.ocr_text` | OCR 结果（B4） |
| `image.vision_description` | 视觉模型描述 |
| `image.vision_model` | 模型名（可追溯用哪个模型生成的） |

这条对应任务书 6.2「禁止将模型生成的图片描述伪装成原始文档事实」。

### 2.4 成本可控的三个闸

1. **缓存**：同一 hash 第二次起 0 成本，且缓存命中不计入预算；
2. **单文档预算**：默认 20 次，超出记 `skipped_budget`；
3. **装饰图跳过**：`provider.calls == 0`（测试里断言了）。

---

## 三、验证

| 项 | 结果 |
|---|---|
| 新增测试 | **14 passed** |
| 离线回归（29 个文件） | **294 passed** |
| ruff | All checks passed |
| 现有调用方改动 | 0 处 |

覆盖点：去重/不同字节区分/空内容拒绝、three 类装饰图、缓存跨实例持久化、缓存命中不重复调用、预算截断、超时返回 None、引擎不可用不发起调用、解析→富化后 `text` 仍为空、装饰图被跳过、无 service 时记 failed。

---

## 四、已知限制

| 限制 | 说明 | 归属 |
|---|---|---|
| `image_path` 存**绝对路径** | 换机器/换目录会失效 | B8 改为「相对路径 + 根目录配置」 |
| 装饰图判定不含"与正文关系" | 目前只看像素统计；图表里的纯色块图例可能被误判 | 后续可用 bbox 与正文重叠度增强 |
| 视觉描述未做结构化输出 | 仍是自由文本 200 字 | 若要"关键实体/关系"可评估 JSON 输出 |
| 缓存是单文件 | 并发写有覆盖风险（当前单进程可接受） | B9 换 SQLite/Redis |
| 图片与正文的顺序 | 图片仍按页尾/文末追加 | B8 结构分块时统一排序 |

---

## 五、下一批（B8）范围

1. **入库接线**：`knowledge.py` 走 `parse_to_ir`，加配置 `parsing.engine=layout|legacy`；
2. **结构感知分块**：以 IR block 为最小单元（表格整体、图片带章节、标题带下属段落），内层复用现有句子打包；
3. **索引字段扩展**：Milvus dynamic 字段 `block_type / section_path / table_id / image_id / parser_version`；
4. **版本切换**：`version = max+1` + 写入后校验 + `active_version` 切换（影子写入）；
5. 回归：294 + 新增分块/索引测试，并保留 `chunk_strategy=legacy` 开关。
