"""把预置的高频问答对写入知识库（可重复执行）。

FAQ 是「秒回通道」：命中后直接返回标准答案，不调用大模型。本脚本把
`scripts/faq_seed_data.py` 里整理好的高频问答批量写入指定知识库，便于
知识库一建好就有可用的秒回内容，而不是空列表。

用法：
    # 预览将要写入的内容，不落库
    uv run python -m scripts.seed_faq --kb 星澜 --dry-run

    # 写入（已存在的同义问题自动跳过，可重复执行）
    uv run python -m scripts.seed_faq --kb 星澜

    # 先清空该知识库已有问答对再写入（谨慎）
    uv run python -m scripts.seed_faq --kb kb_2d273784d4 --replace
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.core.db import open_session  # noqa: E402
from app.core.logging import get_logger, setup_logging  # noqa: E402
from app.models.faq import FaqPair  # noqa: E402
from app.models.kb import Document, KnowledgeBase  # noqa: E402
from app.models.user import User  # noqa: E402
from sqlalchemy import select  # noqa: E402

from scripts.faq_seed_data import FAQS  # noqa: E402

logger = get_logger(__name__)

# 归一化时剔除的字符：只比较语义文本，避免「？」「?」「空格」造成重复写入
_IGNORED = set(" \t\r\n？?！!。.，,、；;：:（）()【】[]\"'“”‘’")


def normalize(text: str) -> str:
    """去掉空白与常见标点，用于判断两条问题是否重复。"""
    return "".join(ch for ch in text if ch not in _IGNORED).lower()


def pick_kb(session, keyword: str | None) -> KnowledgeBase:
    """按 ID 或名称关键字定位知识库；未指定时取文档数最多且属于单人的库。"""
    if keyword:
        kb = session.scalar(select(KnowledgeBase).where(KnowledgeBase.kb_id == keyword))
        if kb is None:
            kb = session.scalar(
                select(KnowledgeBase)
                .where(KnowledgeBase.name.like(f"%{keyword}%"))
                .order_by(KnowledgeBase.created_at)
            )
        if kb is None:
            raise SystemExit(f"未找到匹配「{keyword}」的知识库，请用 --kb 指定 kb_id 或名称")
        return kb

    rows = session.scalars(select(KnowledgeBase)).all()
    if not rows:
        raise SystemExit("数据库中没有任何知识库，请先创建知识库并上传文档")

    def doc_count(kb: KnowledgeBase) -> int:
        return len(session.scalars(select(Document.doc_id).where(Document.kb_id == kb.kb_id)).all())

    rows.sort(key=doc_count, reverse=True)
    return rows[0]


def main() -> int:
    parser = argparse.ArgumentParser(description="写入预置高频问答对")
    parser.add_argument("--kb", help="知识库 ID 或名称关键字，缺省取文档最多的库")
    parser.add_argument("--user", help="归属账号用户名，缺省取知识库的 owner")
    parser.add_argument("--replace", action="store_true", help="先删除该库已有问答对再写入")
    parser.add_argument("--dry-run", action="store_true", help="只打印，不写数据库")
    args = parser.parse_args()

    setup_logging()

    with open_session() as session:
        kb = pick_kb(session, args.kb)
        owner_id = kb.owner_id
        if args.user:
            user = session.scalar(select(User).where(User.username == args.user))
            if user is None:
                raise SystemExit(f"用户 {args.user} 不存在")
            owner_id = user.id

        print(f"目标知识库：{kb.name}（{kb.kb_id}），归属用户 id={owner_id}")
        print(f"种子问答对：{len(FAQS)} 条")

        existing = session.scalars(select(FaqPair).where(FaqPair.kb_id == kb.kb_id)).all()
        if args.replace and existing:
            for row in existing:
                session.delete(row)
            session.flush()
            print(f"已清空原有问答对 {len(existing)} 条")
            existing = []

        seen = {normalize(row.question): row for row in existing}
        added = skipped = 0
        for index, item in enumerate(FAQS, start=1):
            key = normalize(item["question"])
            if key in seen:
                skipped += 1
                print(f"  [{index:02d}] 跳过（已存在）：{item['question']}")
                continue
            print(f"  [{index:02d}] 新增：{item['question']}")
            if args.dry_run:
                added += 1
                continue
            session.add(
                FaqPair(
                    kb_id=kb.kb_id,
                    owner_id=owner_id,
                    question=item["question"],
                    answer=item["answer"],
                    enabled=True,
                )
            )
            added += 1

        if args.dry_run:
            session.rollback()
            print(f"\n[dry-run] 预计新增 {added} 条，跳过 {skipped} 条，未写入数据库")
            return 0

        session.commit()
        total = len(session.scalars(select(FaqPair).where(FaqPair.kb_id == kb.kb_id)).all())
        print(f"\n完成：新增 {added} 条，跳过 {skipped} 条，该库现有问答对 {total} 条")
        logger.info("seed_faq done kb=%s added=%s skipped=%s", kb.kb_id, added, skipped)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
