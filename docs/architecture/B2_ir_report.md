# B2 完成报告：Document IR 与统一解析器接口

> 日期：2026-11-21 ｜ 对应任务书：第四章（Document IR）+ 第十一章 B2
> 结论：**完成，未接线生产链路**（按"禁止一次性大改"约束，B2 只交付基础设施）

---

## 一、本批交付内容

| 文件 | 行数 | 职责 |
|---|---|---|
| `backend/app/services/ingest/ir/schema.py` | 231 | IR 数据结构：`DocumentIR` / `DocumentBlock` / `TableBlock` / `TableCell` / `ImageBlock` / `BBox` + `make_block_id` |
| `backend/app/services/ingest/ir/validator.py` | 236 | 10 条校验规则（R1–R10），返回 errors/warnings，不整篇硬拒 |
| `backend/app/services/ingest/ir/serializer.py` | 233 | dataclass ↔ dict ↔ JSON，含嵌套表格/图片还原与落盘读写 |
| `backend/app/services/ingest/ir/compat.py` | 172 | `ParseResult → DocumentIR` 兼容层（老解析器零改动可用） |
| `backend/app/services/ingest/ir/__init__.py` | 44 | 统一导出 |
| `backend/tests/test_ir.py` | 305 | 25 条测试 |

合计新增 **约 1,220 行**（含测试），**未修改任何现有文件**。

---

## 二、关键设计落地情况

| 设计点 | 实现 | 验证 |
|---|---|---|
| 位置型 ID | `{doc_id}:p{page}:{type}{seq}`，无分页时 `px` | `test_make_block_id_*` |
| 类型缩写不冲突 | title=`h`、table=`t`、image=`i`、figure=`fg`、paragraph=`p` | `test_block_id_distinguishes_title_and_table` |
| 允许缺失禁止伪造 | docx/md/txt 的 `page_no` 置 `None` + `page_reason` | `test_compat_marks_docx_page_as_unknown_with_reason` |
| 原始与派生分离 | 校验器检测 `【图片描述】` 与"text == vision_description" | `test_derived_text_must_not_leak_into_text` |
| 表格结构自洽 | `cells` 必须覆盖 `rows × cols`（支持 row_span/col_span） | `test_table_cells_must_cover_all_rows` / `test_merged_cell_covers_grid` |
| 图片必须可追溯 | `image_path` 非空才允许 `ok`，否则降级 `partial` + warning | `test_image_without_path_is_error_but_partial_only_warns` |
| IR 版本受控 | 不支持的 `ir_version` 直接拒 | `test_unsupported_ir_version_is_error` |

---

## 三、兼容层的三个"如实标注"

1. **页码**：pdf/pptx 保留真实页码；docx/md/txt 一律 `None` + `page_reason`（修掉了审计发现的"虚构 page_no"）。
2. **章节**：Markdown 的 heading 层级还原成 `section_path` 栈（`["总则","住宿标准"]`），旧 parser 解析出的 level 不再被丢弃。
3. **图片**：给了 `image_sink` 就落盘并算 sha256；没给则 `image_path=""` + `partial`，**不假装成功**。

---

## 四、验证结果

| 项 | 结果 |
|---|---|
| 新增 IR 测试 | **25 passed**（0 失败） |
| 离线回归子集（24 个纯逻辑测试文件） | **244 passed**（含新增 25） |
| ruff | `All checks passed!`（修复 3 处 import 排序） |
| 生产代码引用 | **0 处**（`grep ingest.ir` 仅命中自身目录）→ 对现有链路零影响 |
| 依赖 MySQL 的 API 测试 | 未执行（本机 MySQL 容器未启动，与环境有关，与本次改动无关） |

---

## 五、遗留与下一批入口

| 项 | 状态 | 归属 |
|---|---|---|
| 图片实际落盘（内容寻址 `data/images/{hash[:2]}/{hash}.png`） | 未做，接口已留 `image_sink` | B7 |
| `document_blocks` / `document_tables` / `document_images` 三张表 | 未建 | B8（与版本切换一起） |
| IR 落盘路径 `data/ir/{doc_id}.json` | 工具已备（`dump_to_path`），未接入入库流程 | B8 |
| 解析器统一接口 `BaseDocumentParser` | 未定义（等 B3 有了第二个实现再抽象，避免过早抽象） | B3 |
| 表格检索文本序列化 | 未做 | B5 |
| IR 与 chunk 的映射（block_id → chunk_id） | 未做 | B8 |

---

## 六、B3 建议范围（PDF 布局解析）

1. `get_text("dict")` 取 span 级 bbox / 字号 / 字体；
2. 块分类（标题/正文/页眉页脚/表格/图片）——先用字号 + 位置 + 正则的规则法，不引模型；
3. 阅读顺序：按栏检测 + 空间排序（双栏样本必须正确）；
4. 页眉页脚去重（同页顶部/底部重复文本）；
5. 产出 `pdf_layout` 解析器，`parser_version=2.0.0`，与 legacy 并存（配置开关）；
6. 对 12 类评测样本中的 4 类（普通 / 多栏 / 图文混排 / 页眉页脚）先建基线。

**通过标准**：多栏样本文本顺序正确；标题识别可人工核对；legacy 与 v2 解析结果可对照；离线测试全绿。
