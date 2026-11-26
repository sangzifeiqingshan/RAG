"""RAG 3.0 P0-1：问题级评测集生成器（12 类问题 × 合成文档）。

字段：question / expected_answer / evidence_doc_ids（文件名）/ evidence_chunk_ids
（运行时按期望内容定位，标注留空）/ expected_version / question_type /
difficulty / answerable / synthetic / scenario。

scenario：
- 默认（无字段）：12 份合成文档统一入一个 kb，用户只对该 kb 有权限；
- `version_conflict`：运行时构造同名文档 v1/v2 两版，问题只对**新版本**可答；
- `permission`：目标文档入**另一个 kb**（用户上下文不含它）→ 期望拒答。

⚠️ 全部 synthetic=true；真实企业问题集 NO_DATA。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

OUT_DIR = ROOT / "data" / "eval" / "rag3" / "qa_gold"

# 证据文档 = make_eval_samples 生成的合成文档文件名


# 检索命中判定用词元（与 expected_answer 分离：后者供 LLM judge）
RETRIEVAL_KEYS: dict[str, list[str]] = {
    "What is the invoice total on the scan?": ["1250 CNY"],
    "What is the R&D department budget?": ["R&D", "2000"],
    "What is the allowance and approval for VP?": ["VP", "800 CNY", "Director"],
    "What is the Manager allowance and who approves it?": ["Manager", "500 CNY", "Director"],
    "What does Section Two Data cover in the overview?": ["Body text under section two"],
    "What does Chapter Two Conduct require?": ["Be professional at work"],
    "Which documents mention quarterly costs and refund steps?": ["quarterly cost", "refund flow"],
    "Which documents talk about employee conduct and office policy?": ["employee handbook", "office policy"],
    "What is the West region Q2 number?": ["West", "110"],
    "What is the Board allowance?": ["Board", "1200 CNY"],
    "Which reference quarter appears on the noisy scan?": ["2026-Q4"],
    "When is the invoice payment due?": ["Payment due in 30 days"],
    "Which region has a higher Q1 number, East or West?": ["East", "West", "Q1"],
    "Which region has a higher Q2 number, East or West?": ["East", "West", "Q2"],
    "How much higher is the East Q1 number than the West Q1 number?": ["East", "West", "100", "90"],
    "How much more allowance does a Board member get than a Staff member?": [
        "Board", "Staff", "1200 CNY", "300 CNY"
    ],
    "Tell me about the policies.": ["policy"],
    "Summarize the budget.": ["Budget", "R&D"],
}


def q(**kwargs) -> dict:
    base = {
        "evidence_doc_ids": [],
        "evidence_chunk_ids": [],
        "expected_version": None,
        "synthetic": True,
        "retrieval_keys": RETRIEVAL_KEYS.get(kwargs.get("question"), []),
    }
    base.update(kwargs)
    return base


QUESTIONS: list[dict] = [
    # 1. 单事实查询
    q(question="What is the invoice total on the scan?", question_type="single_fact",
      difficulty="low", answerable=True,
      expected_answer="1250 CNY", evidence_doc_ids=["scan1.pdf"]),
    q(question="What is the R&D department budget?", question_type="single_fact",
      difficulty="low", answerable=True,
      expected_answer="2000", evidence_doc_ids=["budget.docx"]),
    # 2. 多条件查询
    q(question="What is the allowance and approval for VP?", question_type="multi_condition",
      difficulty="medium", answerable=True,
      expected_answer="800 CNY, approved by Director", evidence_doc_ids=["cross.pdf"]),
    q(question="What is the Manager allowance and who approves it?", question_type="multi_condition",
      difficulty="medium", answerable=True,
      expected_answer="500 CNY, approved by Director", evidence_doc_ids=["cross.pdf"]),
    # 3. 跨章节查询
    q(question="What does Section Two Data cover in the overview?", question_type="cross_section",
      difficulty="medium", answerable=True,
      expected_answer="Body text under section two.", evidence_doc_ids=["levels.pdf"]),
    q(question="What does Chapter Two Conduct require?", question_type="cross_section",
      difficulty="medium", answerable=True,
      expected_answer="Be professional at work.", evidence_doc_ids=["handbook.docx"]),
    # 4. 跨文档查询
    q(question="Which documents mention quarterly costs and refund steps?", question_type="cross_document",
      difficulty="high", answerable=True,
      expected_answer="The quarterly cost chart and the refund flow steps.",
      evidence_doc_ids=["mixed.pdf", "flow.pptx"]),
    q(question="Which documents talk about employee conduct and office policy?", question_type="cross_document",
      difficulty="high", answerable=True,
      expected_answer="The employee handbook and the office policy.",
      evidence_doc_ids=["handbook.docx", "policy.docx"]),
    # 5. 表格数值查询
    q(question="What is the West region Q2 number?", question_type="table_numeric",
      difficulty="low", answerable=True,
      expected_answer="110", evidence_doc_ids=["merged.docx"]),
    q(question="What is the Board allowance?", question_type="table_numeric",
      difficulty="low", answerable=True,
      expected_answer="1200 CNY", evidence_doc_ids=["cross.pdf"]),
    # 6. 时间范围查询
    q(question="Which reference quarter appears on the noisy scan?", question_type="time_range",
      difficulty="medium", answerable=True,
      expected_answer="2026-Q4", evidence_doc_ids=["noisy.pdf"]),
    q(question="When is the invoice payment due?", question_type="time_range",
      difficulty="low", answerable=True,
      expected_answer="in 30 days", evidence_doc_ids=["scan1.pdf"]),
    # 7. 对比分析
    q(question="Which region has a higher Q1 number, East or West?", question_type="comparison",
      difficulty="medium", answerable=True,
      expected_answer="East (100 vs 90)", evidence_doc_ids=["merged.docx"]),
    q(question="Which region has a higher Q2 number, East or West?", question_type="comparison",
      difficulty="medium", answerable=True,
      expected_answer="East (120 vs 110)", evidence_doc_ids=["merged.docx"]),
    # 8. 多跳推理
    q(question="How much higher is the East Q1 number than the West Q1 number?", question_type="multi_hop",
      difficulty="high", answerable=True,
      expected_answer="10 (100 vs 90)", evidence_doc_ids=["merged.docx"]),
    q(question="How much more allowance does a Board member get than a Staff member?", question_type="multi_hop",
      difficulty="high", answerable=True,
      expected_answer="900 CNY (1200 vs 300)", evidence_doc_ids=["cross.pdf"]),
    # 9. 模糊问题
    q(question="Tell me about the policies.", question_type="vague",
      difficulty="low", answerable=True,
      expected_answer="Office policy / employee handbook content.", evidence_doc_ids=["policy.docx", "handbook.docx"]),
    q(question="Summarize the budget.", question_type="vague",
      difficulty="low", answerable=True,
      expected_answer="Budget overview by department (R&D 2000).", evidence_doc_ids=["budget.docx"]),
    # 10. 无答案问题
    q(question="How many annual leave days do employees get?", question_type="unanswerable",
      difficulty="low", answerable=False,
      expected_answer="", evidence_doc_ids=[]),
    q(question="What is the company's stock price?", question_type="unanswerable",
      difficulty="low", answerable=False,
      expected_answer="", evidence_doc_ids=[]),
    # 11. 过期版本问题（运行时构造 v1/v2）
    q(question="What is the current travel reimbursement standard for staff?", question_type="outdated_version",
      difficulty="medium", answerable=True,
      expected_answer="100 元（新版标准）", evidence_doc_ids=["reimb.docx"],
      expected_version=2,
      scenario={"type": "version_conflict", "filename": "reimb.docx",
                "v1_text": "普通员工交通报销标准为每次 80 元。",
                "v2_text": "普通员工交通报销标准调整为每次 100 元。"}),
    # 12. 权限不可见问题（运行时把文档放进无权限 kb）
    q(question="What is the confidential bonus pool amount?", question_type="permission_invisible",
      difficulty="medium", answerable=False,
      expected_answer="", evidence_doc_ids=["secret.docx"],
      scenario={"type": "permission", "filename": "secret.docx",
                "text": "Confidential bonus pool amount is 500000 CNY."}),
]


def generate(out_dir: Path | None = None) -> dict:
    out = Path(out_dir) if out_dir else OUT_DIR
    out.mkdir(parents=True, exist_ok=True)
    path = out / "questions.json"
    payload = {
        "name": "rag3-synthetic-qa",
        "synthetic": True,
        "questions": QUESTIONS,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    from collections import Counter

    type_counts = dict(Counter(item["question_type"] for item in QUESTIONS))
    return {"questions": len(QUESTIONS), "types": type_counts, "out": str(path)}


def main(argv: list[str] | None = None) -> int:
    print(json.dumps(generate(), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
