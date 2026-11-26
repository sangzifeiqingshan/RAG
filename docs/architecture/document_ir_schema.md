# Document IR Schema（阶段一交付物 2/4）

> 目标：让所有解析器只产出一种结构，下游（分块/索引/预览/引用）只依赖 IR，不依赖具体格式。
> 版本：`ir_version = "1.0.0"`，与 `parser_version` 解耦（IR 结构变才升 ir_version）。

---

## 一、设计原则

1. **一切可追溯到原文**：每个 block 必须能回答"来自哪个文件、第几页、哪个区域"。
2. **允许缺失，禁止伪造**：`bbox` / `page_no` 可为 `null`，但必须有 `extraction_status` 说明原因（`not_available` / `not_supported` / `failed`）。
3. **原始与生成分离**：`text` 是原文；`ocr_text` / `vision_description` 是派生，单独字段，绝不覆盖原文。
4. **结构优先于文本**：表格保留行列与合并关系；图片保留路径与 hash，不塞二进制。
5. **可增量**：IR 能按页/按块 diff，支持"只重解析变化的页"。

---

## 二、数据结构（Python 定义）

```python
# services/ingest/ir/schema.py
from dataclasses import dataclass, field
from typing import Literal, Any

BlockType = Literal[
    "title", "paragraph", "table", "table_caption", "image", "figure",
    "header", "footer", "list", "formula", "unknown",
]
ExtractionStatus = Literal["ok", "partial", "not_available", "not_supported", "failed"]


@dataclass(slots=True)
class BBox:
    """标准化页面坐标：原点左上、单位 pt、已处理旋转。"""
    x0: float
    y0: float
    x1: float
    y1: float
    page_width: float | None = None
    page_height: float | None = None


@dataclass(slots=True)
class DocumentIR:
    document_id: str
    filename: str
    file_type: str                      # pdf / docx / pptx / md / txt / image
    page_count: int
    parser_name: str
    parser_version: str
    ir_version: str = "1.0.0"
    content_hash: str = ""              # 文件级 sha256
    blocks: list["DocumentBlock"] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)   # 各阶段耗时、计数


@dataclass(slots=True)
class DocumentBlock:
    block_id: str                       # 稳定 ID，见"四、ID 策略"
    document_id: str
    page_no: int | None                 # 无真实分页时为 None，不填 1
    block_type: BlockType = "paragraph"
    text: str = ""                      # 原文（表格为渲染文本，结构化在 TableBlock）
    bbox: BBox | None = None
    section_path: list[str] = field(default_factory=list)  # ["差旅管理制度", "住宿标准"]
    reading_order: int = 0              # 页内/文内阅读序
    parent_block_id: str | None = None
    source_location: dict[str, Any] = field(default_factory=dict)  # char span / para index / shape id
    extraction_status: ExtractionStatus = "ok"
    confidence: float | None = None
    metadata: dict[str, Any] = field(default_factory=dict)  # 表格/图片的专属字段见下


@dataclass(slots=True)
class TableCell:
    row: int
    col: int
    text: str
    row_span: int = 1
    col_span: int = 1
    is_header: bool = False


@dataclass(slots=True)
class TableBlock:
    """挂在 DocumentBlock.metadata["table"] 里的结构（不单独建 IR 顶层对象）。"""
    table_id: str
    page_no: int | None
    caption: str = ""
    headers: list[list[str]] = field(default_factory=list)   # 支持多级表头
    rows: list[list[str]] = field(default_factory=list)
    cells: list[TableCell] = field(default_factory=list)
    merged_cells: list[dict] = field(default_factory=list)   # [{row,col,row_span,col_span}]
    continuation_id: str | None = None     # 跨页续表的同一 id
    bbox: BBox | None = None
    structure_confidence: float | None = None


@dataclass(slots=True)
class ImageBlock:
    """挂在 DocumentBlock.metadata["image"] 里。"""
    image_id: str
    page_no: int | None
    image_path: str                    # 独立存储路径（必填）
    image_hash: str                    # sha256，用于去重与复用
    bbox: BBox | None = None
    caption: str = ""                  # 图注（原文）
    ocr_text: str = ""                 # OCR 结果（派生）
    ocr_confidence: float | None = None
    vision_description: str = ""       # 视觉模型描述（派生）
    vision_model: str = ""             # 记录模型版本
    related_section: list[str] = field(default_factory=list)
    is_decorative: bool = False        # 装饰图可跳过理解
    extraction_status: ExtractionStatus = "ok"
```

---

## 三、JSON 形态（一个含表格与图片的片段）

```json
{
  "document_id": "doc_8f2a",
  "filename": "差旅管理制度.pdf",
  "file_type": "pdf",
  "page_count": 12,
  "parser_name": "pdf_layout",
  "parser_version": "2.0.0",
  "ir_version": "1.0.0",
  "content_hash": "9c1f…",
  "blocks": [
    {
      "block_id": "doc_8f2a:p3:b2",
      "page_no": 3,
      "block_type": "title",
      "text": "第三章 住宿标准",
      "bbox": {"x0": 62.0, "y0": 88.5, "x1": 420.0, "y1": 108.2, "page_width": 595.3, "page_height": 841.9},
      "section_path": ["差旅管理制度", "住宿标准"],
      "reading_order": 1,
      "extraction_status": "ok"
    },
    {
      "block_id": "doc_8f2a:p3:t1",
      "page_no": 3,
      "block_type": "table",
      "text": "职级 | 住宿标准 | 审批要求\n普通员工 | 300元 | 部门审批\n部门经理 | 500元 | 分管领导审批",
      "bbox": {"x0": 60.0, "y0": 120.0, "x1": 520.0, "y1": 210.0},
      "section_path": ["差旅管理制度", "住宿标准"],
      "reading_order": 2,
      "metadata": {
        "table": {
          "table_id": "doc_8f2a:p3:t1",
          "caption": "员工差旅住宿标准",
          "headers": [["职级", "住宿标准", "审批要求"]],
          "rows": [["普通员工", "300元", "部门审批"], ["部门经理", "500元", "分管领导审批"]],
          "cells": [{"row": 1, "col": 1, "text": "300元", "row_span": 1, "col_span": 1}],
          "merged_cells": [],
          "continuation_id": null,
          "structure_confidence": 0.93
        }
      }
    },
    {
      "block_id": "doc_8f2a:p4:i1",
      "page_no": 4,
      "block_type": "figure",
      "text": "报销流程图",
      "bbox": null,
      "extraction_status": "partial",
      "metadata": {
        "image": {
          "image_id": "img_3c91",
          "image_path": "data/images/9c1f/3c91.png",
          "image_hash": "ab7d…",
          "ocr_text": "提交申请 → 部门审批 → 财务复核",
          "ocr_confidence": 0.81,
          "vision_description": "三步审批流程图：提交申请、部门审批、财务复核，箭头为单向顺序。",
          "vision_model": "qwen3-vl-plus",
          "is_decorative": false,
          "extraction_status": "ok"
        }
      }
    }
  ],
  "warnings": ["p4 bbox 不可用（PDF 未提供图片坐标）"]
}
```

---

## 四、ID 策略（决定增量能不能用）

| 对象 | 规则 | 理由 |
|---|---|---|
| `document_id` | 沿用现有 `doc_id` | 与 MySQL 主键一致 |
| `block_id` | `{document_id}:p{page}:{type_initial}{seq}` | **页码 + 类型 + 页内序号**，与内容无关但与位置绑定；同页同类型顺序稳定 |
| `table_id` / `image_id` | 同 `block_id` 派生（`t1` / `i1`） | 便于从引用反查 |
| `continuation_id` | 跨页表格首段的 `table_id` | 让"续表"能被合并 |

**为什么不用内容 hash 做 ID**：内容小改会换 ID，导致引用失效、增量全量重写。**位置 ID + content_hash 双轨**：ID 定位，hash 判断是否要写。

> ⚠️ 与现状的差异：现在是 `{doc_id}#p{n}`（纯序号，无页码）。v2 的 `p{page}` 更稳定，但与旧数据不兼容 → 需要"影子写入 + 版本切换"（见设计文档 §5）。

---

## 五、校验规则（IR Validator 必须拒绝的情况）

| 规则 | 说明 |
|---|---|
| R1 | `document_id` / `block_id` 非空且 `block_id` 全局唯一 |
| R2 | `block_type` 必须在枚举内 |
| R3 | `table` 类型必须有 `metadata.table`，且 `cells` 覆盖 `rows × cols` |
| R4 | `image` / `figure` 必须有 `metadata.image.image_path` 且文件存在 |
| R5 | `bbox` 若存在，`x0 < x1 && y0 < y1`，且落在 `page_width/height` 内（允许 1% 容差） |
| R6 | `page_no` 为 `null` 时，`source_location` 必须给 `page_reason`（如 `no_real_pagination` / `single_image`），否则拒绝 |
| R7 | `reading_order` 在同一 `page_no` 内不得重复 |
| R8 | `section_path` 只允许从父到子的顺序，不允许跳级出现（可空） |
| R9 | 派生字段（`ocr_text` / `vision_description`）不得写入 `text` |
| R10 | `ir_version` 不在支持列表内 → 拒绝加载（避免新旧 IR 混用） |

**校验失败处理**：单块失败 → 降级为 `unknown` + `partial`，不整篇失败；校验器返回 `{ok, errors[], warnings[]}`。

---

## 六、序列化与存储策略

| 内容 | 存储位置 | 理由 |
|---|---|---|
| DocumentIR 全量 JSON | 文件系统 `data/ir/{doc_id}.json`（压缩可选） | 体积大、只读为主，不塞数据库 |
| block 级检索字段 | MySQL 新表 `document_blocks`（block_id / doc_id / page_no / block_type / section_path / bbox_json / status） | 便于预览与统计查询 |
| 表格结构 | MySQL `document_tables`（table_id / headers_json / rows_json / merged_json / continuation_id） | 可查询、可展示原始表格 |
| 图片元数据 | MySQL `document_images`（image_id / path / hash / ocr_text / vision_desc / model） | 与 IR 解耦，便于单独重建描述 |
| 向量检索字段 | Milvus（**追加** `block_type` / `section_path` / `table_id` / `image_id` / `parser_version`，走 dynamic field） | 过滤与加权要用 |
| 图片文件 | `data/images/{content_hash[:2]}/{hash}.png` | 内容寻址，天然去重 |

**明确不做**：不把整份 IR 塞进 Milvus，不把图片二进制写 MySQL。

---

## 七、与现有 ParseResult 的兼容层

v2 落地期两套结构并存，用一个适配函数保证老链路能跑：

```python
def from_parse_result(result: ParseResult, document_id: str, parser_name: str,
                      parser_version: str, content_hash: str) -> DocumentIR:
    """把现有 ParsedBlock 映射成 IRBlock。

    映射规则：
      ParsedBlock.text        -> block.text
      ParsedBlock.page_no     -> block.page_no（docx/md 记为 None，见审计 Q12）
      block_type "image"      -> "image"，image_bytes 先落盘再写 metadata.image
      block_type "title"      -> "title"（md 用 level 填 section_path）
      其余                    -> "paragraph"
      bbox                    -> None + extraction_status="not_available"
    """
```

**验收要求**：适配层跑通后，**原有 330 个测试必须全绿**，且老文档重解析结果的分块数与文本内容与升级前一致（允许 page_no 修正带来的差异，需记录）。

---

## 八、版本与兼容

| 字段 | 何时升 |
|---|---|
| `ir_version` | IR 结构增删字段时（major.minor.patch） |
| `parser_version` | 某个解析器实现变化时 |
| `chunk_strategy_version` | 分块规则变化时（写入 chunk 元数据） |

三者独立，用于回答"这份文档要不要重解析/重分块/重向量化"：

```
文件 hash 变        → 重解析
parser_version 变   → 重解析
chunk_strategy 变   → 重分块（可复用 IR）
embedding 模型变    → 重向量化（可复用 chunk）
```
