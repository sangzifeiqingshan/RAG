# B10（中）完成报告：结构预览 API

> 日期：2026-11-21 ｜ 对应任务书：7.1–7.3（结构/表格/图片预览的数据接口）
> 结论：**三个端点完成，用 SQLite + 真实 HTTP 请求验证**。离线回归 **359 passed**。

---

## 一、交付

| 文件 | 行数 | 职责 |
|---|---|---|
| `api/v1/structure.py` | 97 | 3 个端点：结构总览 / 单表 / 单图 |
| `api/main.py`（改） | +2 | 注册路由（additive） |
| `tests/test_structure_api.py` | 236 | 6 条，走 TestClient + SQLite + JWT |

### 端点

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/documents/{doc_id}/structure?version=` | 块/表格/图片 + counts + `active_version` |
| GET | `/api/v1/documents/{doc_id}/tables/{table_id}` | 单表结构（headers / rows / merged） |
| GET | `/api/v1/documents/{doc_id}/images/{image_id}` | 单图元数据（OCR / 视觉描述 / hash） |

不传 `version` 时读 `active_version`；传了就按指定版本查——**这是新旧解析结果对照实验的入口**。

---

## 二、鉴权：复用现有逻辑，越权一律 404

```python
def _doc_or_404(db, doc_id, user):
    try:
        return knowledge.get_document(db, doc_id, user.id)
    except KnowledgeError as exc:
        raise HTTPException(404, str(exc))
```

- 未登录 → 401（沿用 `HTTPBearer`）
- 别人的文档 → **404 而不是 403**：不泄露"这个 doc_id 存在"这一信息
- 版本不存在 → 200 + 空数组 + 明确的 `version`（不是 404，因为文档确实存在）

---

## 三、测试里踩到的坑（值得记）

第一版用 `sqlite:///:memory:`，直接 `no such table: documents`：

> **TestClient 在另一个线程里跑应用**，`:memory:` 库按连接隔离 → 端点拿到的是一个空库。

改成 `sqlite://` + `StaticPool`（全线程共用一个连接）后通过。
排查思路记下来：**报"表不存在"而不是"连不上"，八成是"连到了另一个库"，不是没建表。**

---

## 四、验证

| 用例 | 断言 |
|---|---|
| 结构总览 | `counts = {blocks:3, tables:1, images:1}`、`active_version=1`、bbox 完整、表格行列正确 |
| 未登录 | 401 |
| 他人文档 | 404（不泄露存在性） |
| 不存在的版本 | 200 + 全 0 计数，`version=9` |
| 单表命中/未命中 | 200 返回 `headers`；404 |
| 单图 | 200 返回 `vision_description` / `image_hash` |

---

## 五、前端为什么还没做

`frontend/` 只有 vite，**没有 vitest**。按任务书"所有新增功能必须有自动化测试"，写一个没有测试的 Vue 页面不符合规范；装 vitest 又需要联网。

替代方案（等环境）：页面只做"渲染 `structure` 接口返回的 JSON"，逻辑很薄；等测试框架到位再补。

---

## 六、累计状态

| 批次 | 状态 |
|---|---|
| B1–B7、B8a、B8b、B8c（全部）、B9、B10 上半 + **B10 中** | ✅ |
| knowledge.py 替换调用点 | ⏸ 需 MySQL（3 行，开关已就位） |
| 检索端 version 过滤 | ⏸ 需 MySQL |
| 前端三 tab | ⏸ 需前端测试框架 |
| 真实样本基线 | ⏸ 需真实文档 |

**累计新增约 5,300 行（测试 2,750 行），359 条离线测试全绿，默认行为未变（engine=legacy）。**
