"""FAQ 匹配单元测试。"""

from __future__ import annotations

from app.services.faq import cosine, match_faq


def test_cosine_dot_product() -> None:
    assert cosine([1.0, 0.0], [1.0, 0.0]) == 1.0
    assert cosine([1.0, 0.0], [0.0, 1.0]) == 0.0


def test_cosine_normalized_vectors() -> None:
    # 两个归一化向量点积即余弦
    assert abs(cosine([0.6, 0.8], [0.6, 0.8]) - 1.0) < 1e-9


class _FakeDb:
    """假 db：scalars() 返回带 .all() 的对象，模拟 SQLAlchemy Result。"""

    def __init__(self, candidates):
        self._candidates = candidates

    def scalars(self, *a, **k):
        return _FakeResult(self._candidates)


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _FaqRow:
    """模拟 FaqPair ORM 行（有 id/question/answer）。"""

    def __init__(self, faq_id: int, question: str, answer: str):
        self.id = faq_id
        self.question = question
        self.answer = answer


def test_match_faq_hits_above_threshold(monkeypatch) -> None:
    from app.core.settings import get_settings

    cfg = get_settings()
    monkeypatch.setattr(cfg.spec.faq, "enabled", True)
    monkeypatch.setattr(cfg.spec.faq, "similarity_threshold", 0.85)

    # 模拟 embed_texts：query 与候选问题返回可控向量
    def _fake_embed(texts):
        result = []
        for t in texts:
            # 用首字符区分：query 与候选高度相似
            if t == "数据库连接超时怎么排查":
                result.append({"dense": [1.0, 0.0], "sparse": {}})
            else:
                result.append({"dense": [0.98, 0.0], "sparse": {}})
        return result

    import app.services.faq as faq_module

    monkeypatch.setattr(faq_module, "embed_texts", _fake_embed)

    db = _FakeDb([_FaqRow(1, "数据库连接超时怎么排查", "标准答案A")])
    hit = match_faq(db, "数据库连接超时怎么排查", ["kb_a"])
    assert hit is not None
    assert hit.answer == "标准答案A"
    assert hit.score >= 0.85


def test_match_faq_miss_below_threshold(monkeypatch) -> None:
    from app.core.settings import get_settings

    cfg = get_settings()
    monkeypatch.setattr(cfg.spec.faq, "enabled", True)
    monkeypatch.setattr(cfg.spec.faq, "similarity_threshold", 0.85)

    def _fake_embed(texts):
        result = []
        for t in texts:
            if t == "问题":
                result.append({"dense": [1.0, 0.0], "sparse": {}})
            else:
                result.append({"dense": [0.0, 1.0], "sparse": {}})  # 正交，相似度 0
        return result

    import app.services.faq as faq_module

    monkeypatch.setattr(faq_module, "embed_texts", _fake_embed)

    db = _FakeDb([_FaqRow(1, "无关问题", "答案")])
    assert match_faq(db, "问题", ["kb_a"]) is None


def test_match_faq_disabled_returns_none(monkeypatch) -> None:
    from app.core.settings import get_settings

    cfg = get_settings()
    monkeypatch.setattr(cfg.spec.faq, "enabled", False)
    assert match_faq(None, "问题", ["kb_a"]) is None


def test_match_faq_empty_query_returns_none() -> None:
    assert match_faq(None, "  ", ["kb_a"]) is None


def test_match_faq_no_candidates_returns_none(monkeypatch) -> None:
    from app.core.settings import get_settings

    cfg = get_settings()
    monkeypatch.setattr(cfg.spec.faq, "enabled", True)
    assert match_faq(_FakeDb([]), "问题", ["kb_a"]) is None


def test_match_faq_embed_failure_degrades(monkeypatch) -> None:
    from app.core.settings import get_settings

    cfg = get_settings()
    monkeypatch.setattr(cfg.spec.faq, "enabled", True)

    import app.services.faq as faq_module

    def _boom(texts):
        raise RuntimeError("模型不可用")

    monkeypatch.setattr(faq_module, "embed_texts", _boom)

    db = _FakeDb([_FaqRow(1, "问题", "答案")])
    assert match_faq(db, "问题", ["kb_a"]) is None
