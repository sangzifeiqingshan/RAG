# B8c 预备报告：IR 落盘与阶段常量

> 日期：2026-11-21 ｜ 对应任务书：9.1（任务阶段）、IR 存储策略
> 结论：**两个前置件完成**。9 条新测试，离线回归 **342 passed**。
> 接线本身（knowledge.py / 迁移 / 版本切换）仍需 MySQL，见第三节。

---

## 一、交付

| 文件 | 行数 | 职责 |
|---|---|---|
| `services/ingest/ir_store.py` | 92 | IR 落盘 `data/ir/{doc_id}.json`：原子写入、大小上限、防路径穿越 |
| `services/ingest/stages.py` | 69 | 11 个入库阶段常量 + 进度百分比 + 下一阶段 + 展示名 |
| `tests/test_ir_store_stages.py` | 130 | 9 条 |

### 1.1 IR 落盘

| 行为 | 实现 |
|---|---|
| 原子写 | 先写 `.json.tmp` 再 `os.replace`，不会读到半截 JSON |
| 大小上限 | 默认 20MB；超限**跳过并计数**，不抛异常（不阻断入库） |
| 路径安全 | `document_id` 里的 `/ \ ..` 全部替换，避免写到目录外 |
| 损坏容错 | `load()` 遇到坏 JSON 返回 `None`，不抛 |
| 清理 | `delete()` / `list_documents()` 按 doc_id 一文件 |

**为什么 IR 不存库**：IR 含 bbox 与表格单元格，体积大、只读为主；MySQL 只存"块级检索字段"，完整 IR 留文件（IR 文档第六节已定）。

### 1.2 阶段常量

```
file_inspection → parsing → layout_analysis → ocr → table_extraction
→ vision_understanding → ir_validation → chunking → embedding → indexing → completed
```

- `progress_percent()` 单调递增，`completed` = 100，`failed` = 0；
- `next_stage()` 到末态返回 `None`；
- 只做常量与纯函数，不改现有 `ingest_jobs.status`（pending/running/done/failed/partial），避免破坏现有状态机。

---

## 二、验证

| 用例 | 断言 |
|---|---|
| 往返 | 存→取后 bbox / page_count 保持一致 |
| 超限 | 返回 `None`、`skipped_too_large=1`、不落盘 |
| 缺失/损坏 | `load()` 返回 `None` |
| 列表/删除 | 顺序稳定、重复删除返回 False |
| 路径穿越 | `../../evil` 不会逃出根目录 |
| 无残留 | 目录里没有 `.tmp` 文件 |
| 阶段 | 百分比单调、末态 100、未知阶段抛错 |

---

## 三、仍然卡住的部分（明确未做）

| 项 | 为什么不能做 |
|---|---|
| `knowledge.py` 接线 | 要验证"MySQL chunk 数 == Milvus 向量数""切换后只命中新版本"，无数据库就是写完跑不了 |
| 三个新表 + `documents.active_version` 迁移 | 同上；且迁移必须 upgrade/downgrade 双向验证 |
| `GET /documents/{id}/structure` 等端点 | 依赖上面的表与迁移 |
| 前端三 tab 页面 | 前端工程没有 vitest，加测试要装依赖；且接口未就绪只能对 mock 写死 |
| 12 类真实样本 + 基线 | 需要真实企业文档；自造样本 + 自造 gold 的数字没有意义 |

---

## 四、累计状态

| 批次 | 状态 |
|---|---|
| B1–B7、B8a、B8b、B9、B10 上半、**B8c 预备** | ✅ |
| B8c 接线、B10 下半 | ⏸ 需 MySQL |
| 真实样本基线 | ⏸ 需用户文档 |

**累计新增约 4,600 行（测试 2,230 行），342 条离线测试全绿，现有调用方 0 处改动。**

> 附：`backend/tests/test_permissions.py` 有 1 处历史 import 排序告警（非本次引入），未擅自改动。
