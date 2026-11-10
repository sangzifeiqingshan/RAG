"""拒答阈值标定 v3：在 12 份、跨 7 种文体的语料上复验阈值。

v2 的语料只有 1 份文档、2 个分块，`score_threshold=0.02` 与
`coverage_threshold=0.5` 都建立在这个规模上。本脚本把语料扩到 12 份
（Markdown / PDF / PPTX 三种载体，公文体、条款式、问答式、口语化、要点式、
技术文档、表格密集七种文体），重新测量三件事：

1. 域内问题的重排 top1 是否仍然远离 0.02 —— 决定"空召回保护"是否安全；
2. 域外问题（尤其是共享实体的难负例）的 top1 上界 —— 决定任何"绝对阈值
   判可答性"的方案是否成立；
3. 问题措辞风格（贴近原文 vs 口语换词）对分数的影响 —— v2 发现重排对
   "省略式问句 + 列表式片段"跨形式匹配很弱，需要在更大语料上复核。

同时统计 hit@3：金标证据是否真的被检索到。检索没召回时，讨论阈值毫无意义，
这是必须与阈值分开看的指标。

用法：
    uv run python -m scripts.calibrate_v3
    uv run python -m scripts.calibrate_v3 --tenant calib --kb kb_calib_v1
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.settings import get_settings  # noqa: E402
from app.services.retrieve.filters import UserContext  # noqa: E402
from app.services.retrieve.pipeline import retrieve  # noqa: E402

DOCS = (
    "员工手册",
    "财务报销制度",
    "2026年度经营分析",
    "数据安全管理办法",
    "星澜舒宁片说明书",
    "客服退款SOP",
    "产品FAQ",
    "项目复盘会议纪要",
    "采购合同",
    "API接口文档",
    "新员工入职培训",
    "设备巡检记录",
)


@dataclass(frozen=True, slots=True)
class Q:
    """一条标定问题。

    text  问题文本
    doc   金标来源文档（便于按文档看分布）
    gold  金标证据关键词，用于判断 hit@3，不参与阈值计算
    style direct=措辞贴近原文；colloquial=口语、省略、换词
    """

    text: str
    doc: str
    gold: tuple[str, ...]
    style: str = "direct"


IN_DOMAIN: tuple[Q, ...] = (
    # ---------------- 员工手册
    Q("年假是怎么算的", "员工手册", ("年休假",)),
    Q("我干了六年，年假能休几天", "员工手册", ("十天",), "colloquial"),
    Q("迟到几次会影响全勤", "员工手册", ("全勤",)),
    Q("早上可以晚点到吗", "员工手册", ("弹性",), "colloquial"),
    Q("婚假有几天", "员工手册", ("婚假",)),
    Q("产假多少天", "员工手册", ("产假",)),
    Q("男员工陪产假多久", "员工手册", ("陪产假",), "colloquial"),
    Q("病假超过三天需要谁审批", "员工手册", ("人力资源业务伙伴",)),
    Q("旷工一天怎么处理", "员工手册", ("旷工",)),
    Q("加班调休多久内必须用完", "员工手册", ("六个月",), "colloquial"),
    Q("工资每个月几号发", "员工手册", ("次月十五日",), "colloquial"),
    Q("绩效工资的系数是怎么定的", "员工手册", ("绩效工资系数",)),
    Q("离职后保密义务还有效吗", "员工手册", ("离职后二年",), "colloquial"),
    Q("公司给员工交哪些保险", "员工手册", ("住房公积金",), "colloquial"),
    # ---------------- 财务报销制度
    Q("出差住宿费最多能报多少", "财务报销制度", ("一线城市",), "colloquial"),
    Q("P6去上海出差，酒店标准是多少", "财务报销制度", ("700",), "colloquial"),
    Q("出差餐补一天多少钱", "财务报销制度", ("一百元",), "colloquial"),
    Q("报销要在多久内提交", "财务报销制度", ("三十个自然日",), "colloquial"),
    Q("多大的金额需要首席执行官审批", "财务报销制度", ("首席执行官",)),
    Q("发票抬头有什么要求", "财务报销制度", ("纳税人识别号",), "colloquial"),
    Q("电子发票能不能用截图报销", "财务报销制度", ("不接受截图",), "colloquial"),
    Q("借款多久必须核销", "财务报销制度", ("十五个工作日",), "colloquial"),
    Q("预付款最多能付多少比例", "财务报销制度", ("百分之三十",)),
    # ---------------- 2026年度经营分析
    Q("去年营业收入是多少", "2026年度经营分析", ("8.6 亿",), "colloquial"),
    Q("综合毛利率是多少", "2026年度经营分析", ("41.2",)),
    Q("哪条产品线收入最高", "2026年度经营分析", ("智能门锁",), "colloquial"),
    Q("研发投入占营业收入多少", "2026年度经营分析", ("22%",)),
    Q("今年的收入目标是多少", "2026年度经营分析", ("11.5 亿",), "colloquial"),
    Q("公司现在有多少员工", "2026年度经营分析", ("1240",), "colloquial"),
    Q("海外市场完成得怎么样", "2026年度经营分析", ("62%",), "colloquial"),
    # ---------------- 数据安全管理办法
    Q("公司数据分几个级别", "数据安全管理办法", ("L4",), "colloquial"),
    Q("账号密码多久要换一次", "数据安全管理办法", ("九十天",), "colloquial"),
    Q("审计日志保留多长时间", "数据安全管理办法", ("一百八十天",)),
    Q("发现数据泄露多久内要上报", "数据安全管理办法", ("两小时",), "colloquial"),
    Q("秘密级数据能存到个人网盘吗", "数据安全管理办法", ("个人云盘",), "colloquial"),
    Q("数据要出境需要做什么", "数据安全管理办法", ("安全评估",), "colloquial"),
    # ---------------- 星澜舒宁片说明书
    Q("这个药一天吃几次", "星澜舒宁片说明书", ("一日 2 次",), "colloquial"),
    Q("孕妇能不能吃这个药", "星澜舒宁片说明书", ("妊娠期妇女禁用",), "colloquial"),
    Q("最多能连续吃几天", "星澜舒宁片说明书", ("14 天",), "colloquial"),
    Q("不良反应发生率是多少", "星澜舒宁片说明书", ("3.2%",)),
    Q("吃药期间能开车吗", "星澜舒宁片说明书", ("驾驶机动车",), "colloquial"),
    # ---------------- 客服退款SOP
    Q("退款多久能到账", "客服退款SOP", ("3 至 5 个工作日",), "colloquial"),
    Q("无理由退货是几天内", "客服退款SOP", ("7 个自然日",), "colloquial"),
    Q("质量问题多少天内可以退", "客服退款SOP", ("15 个自然日",), "colloquial"),
    Q("客服首次响应时间是多久", "客服退款SOP", ("30 秒",)),
    Q("退货运费谁来承担", "客服退款SOP", ("往返运费",), "colloquial"),
    # ---------------- 产品FAQ
    Q("门锁电池能用多久", "产品FAQ", ("12 个月",), "colloquial"),
    Q("最多能录多少个指纹", "产品FAQ", ("100 组",), "colloquial"),
    Q("断网了还能开门吗", "产品FAQ", ("本地验证",), "colloquial"),
    Q("密码可以设置几位", "产品FAQ", ("6 至 12 位",), "colloquial"),
    Q("门锁保修几年", "产品FAQ", ("2 年",), "colloquial"),
    Q("能连5GHz的WiFi吗", "产品FAQ", ("2.4GHz",), "colloquial"),
    # ---------------- 项目复盘会议纪要
    Q("门锁3.0为什么延期", "项目复盘会议纪要", ("模具",), "colloquial"),
    Q("产线停了多少天", "项目复盘会议纪要", ("11 天",), "colloquial"),
    Q("第二供应商什么时候到位", "项目复盘会议纪要", ("3 月底",), "colloquial"),
    # ---------------- 采购合同
    Q("预付款比例是多少", "采购合同", ("30%",)),
    Q("质保期多长时间", "采购合同", ("24 个月",), "colloquial"),
    Q("逾期交付的违约金怎么算", "采购合同", ("0.05%",), "colloquial"),
    Q("发生争议去哪里起诉", "采购合同", ("合同签订地",), "colloquial"),
    Q("开票税率是多少", "采购合同", ("13%",), "colloquial"),
    # ---------------- API接口文档
    Q("接口限流是多少", "API接口文档", ("100 QPS",)),
    Q("鉴权令牌怎么放在请求里", "API接口文档", ("Bearer",), "colloquial"),
    Q("回调失败会重试几次", "API接口文档", ("五次",), "colloquial"),
    Q("远程开锁接口返回什么状态码", "API接口文档", ("202",), "colloquial"),
    # ---------------- 新员工入职培训
    Q("试用期是几个月", "新员工入职培训", ("3 个月",), "colloquial"),
    Q("转正申请什么时候提交", "新员工入职培训", ("10 个工作日",), "colloquial"),
    Q("工牌丢了怎么办", "新员工入职培训", ("30 元",), "colloquial"),
    # ---------------- 设备巡检记录
    Q("电机温度不能超过多少", "设备巡检记录", ("65 摄氏度",), "colloquial"),
    Q("接地电阻要求是多少", "设备巡检记录", ("4 欧姆",), "colloquial"),
    Q("OEE目标值是多少", "设备巡检记录", ("85%",)),
)

# 共享实体的难负例：问题里的名词在语料里出现过，但语料没有答案。
# 这类问题才是阈值的真正上界——如果它们分数很高，任何绝对阈值都会误判。
HARD_NEGATIVE: tuple[Q, ...] = (
    Q("门锁电池的容量是多少毫安时", "产品FAQ", ()),
    Q("公司有没有股票期权", "员工手册", ()),
    Q("2025年第四季度营收是多少", "2026年度经营分析", ()),
    Q("L4级数据泄露会怎么处罚", "数据安全管理办法", ()),
    Q("儿童可以吃星澜舒宁片吗", "星澜舒宁片说明书", ()),
    Q("退款被拒绝后可以申诉吗", "客服退款SOP", ()),
    Q("采购合同可以续签吗", "采购合同", ()),
    Q("接口有没有gRPC版本", "API接口文档", ()),
    Q("公司有几个分公司", "新员工入职培训", ()),
    Q("服务器机房在哪个城市", "数据安全管理办法", ()),
    Q("门锁支持HomeKit吗", "产品FAQ", ()),
    Q("员工体检包括哪些项目", "新员工入职培训", ()),
    Q("云存储套餐一年多少钱", "产品FAQ", ()),
    Q("竞业限制补偿金怎么算", "员工手册", ()),
    Q("指纹识别用的是哪家芯片", "产品FAQ", ()),
    Q("差旅住宿发票需要附消费明细吗", "财务报销制度", ()),
    Q("年假可以转让给同事吗", "员工手册", ()),
    Q("供应商恒睿的月产能是多少", "采购合同", ()),
    Q("门锁固件升级失败怎么恢复", "API接口文档", ()),
    Q("员工餐厅几点开门", "新员工入职培训", ()),
)

EASY_NEGATIVE: tuple[Q, ...] = (
    Q("今天北京天气怎么样", "-", ()),
    Q("红烧肉怎么做", "-", ()),
    Q("帮我写一首关于春天的诗", "-", ()),
    Q("推荐几本好看的小说", "-", ()),
    Q("今天上证指数涨了多少", "-", ()),
    Q("把这段话翻译成英文", "-", ()),
)


def _percentile(values: list[float], ratio: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    position = min(len(ordered) - 1, max(0, int(round(ratio * (len(ordered) - 1)))))
    return ordered[position]


def _hit(contexts, gold: tuple[str, ...]) -> bool:
    if not gold:
        return False
    joined = "\n".join(item.text for item in contexts[:3])
    return any(word in joined for word in gold)


def main() -> int:
    parser = argparse.ArgumentParser(description="标定拒答阈值 v3")
    parser.add_argument("--tenant", default="calib")
    parser.add_argument("--kb", default="kb_calib_v1")
    parser.add_argument("--json", default=str(ROOT / "logs" / "calib_v3.json"))
    args = parser.parse_args()

    spec = get_settings().spec
    ctx = UserContext(
        tenant_id=args.tenant,
        depts=[],
        levels=["public", "internal"],
        kb_ids=[args.kb],
    )

    rows: list[dict[str, object]] = []
    print(
        f"\n当前阈值：score_threshold={spec.reranker.score_threshold}  "
        f"coverage_threshold={spec.reranker.coverage_threshold}"
    )
    print(f"语料范围：tenant={args.tenant}  kb={args.kb}\n")

    for label, group in (
        ("IN", IN_DOMAIN),
        ("HARD_NEG", HARD_NEGATIVE),
        ("EASY_NEG", EASY_NEGATIVE),
    ):
        print(f"{'组':<9}{'风格':<11}{'top1':>7}{'hit':>5}  {'金标':<10} 问题")
        print("-" * 96)
        for item in group:
            result = retrieve(item.text, ctx)
            top1 = result.rerank_top1
            hit = _hit(result.contexts, item.gold)
            rows.append(
                {
                    "group": label,
                    "style": item.style,
                    "query": item.text,
                    "doc": item.doc,
                    "top1": round(top1, 4),
                    "hit3": hit,
                    "fused": result.fused_count,
                    "contexts": len(result.contexts),
                    "refused": result.refused,
                }
            )
            mark = "✓" if hit else ("·" if label != "IN" else "✗")
            print(f"{label:<9}{item.style:<11}{top1:>7.3f}{mark:>5}  {item.doc:<10} {item.text}")
        print()

    def scores(group: str, style: str | None = None) -> list[float]:
        return [
            float(row["top1"])
            for row in rows
            if row["group"] == group and (style is None or row["style"] == style)
        ]

    print("=" * 96)
    print(f"{'分组':<22}{'n':>4}{'min':>8}{'p25':>8}{'med':>8}{'p75':>8}{'max':>8}")
    print("-" * 96)
    buckets = [
        ("IN 全部", scores("IN")),
        ("IN 贴近原文", scores("IN", "direct")),
        ("IN 口语换词", scores("IN", "colloquial")),
        ("HARD_NEG 共享实体", scores("HARD_NEG")),
        ("EASY_NEG 无关", scores("EASY_NEG")),
    ]
    for name, values in buckets:
        if not values:
            continue
        print(
            f"{name:<22}{len(values):>4}{min(values):>8.3f}{_percentile(values, 0.25):>8.3f}"
            f"{_percentile(values, 0.5):>8.3f}{_percentile(values, 0.75):>8.3f}{max(values):>8.3f}"
        )

    in_all = scores("IN")
    neg_all = scores("HARD_NEG") + scores("EASY_NEG")
    in_min, neg_max = min(in_all), max(neg_all)
    print("-" * 96)
    print(
        f"域内最低 {in_min:.3f} | 域外最高 {neg_max:.3f} | "
        f"{'有重叠' if neg_max >= in_min else f'空档 {in_min / max(neg_max, 1e-6):.1f}x'}"
    )

    hit_in = [row for row in rows if row["group"] == "IN"]
    hit_rate = sum(1 for row in hit_in if row["hit3"]) / max(len(hit_in), 1)
    miss = [row["query"] for row in hit_in if not row["hit3"]]
    print(
        f"hit@3（金标证据进入前三条父块）：{hit_rate:.1%}  {len(hit_in) - len(miss)}/{len(hit_in)}"
    )
    if miss:
        print(f"未命中 {len(miss)} 条：" + "；".join(miss[:6]))

    print("\n阈值扫描（检索层把 top1 < t 判为空召回）：")
    print(f"{'阈值':>8}{'域内误拒':>10}{'难负例放行':>12}{'易负例放行':>12}")
    print("-" * 44)
    sweep = []
    for threshold in (0.0, 0.01, 0.02, 0.05, 0.08, 0.1, 0.15, 0.2, 0.3):
        reject_in = sum(1 for value in in_all if value < threshold)
        pass_hard = sum(1 for value in scores("HARD_NEG") if value >= threshold)
        pass_easy = sum(1 for value in scores("EASY_NEG") if value >= threshold)
        sweep.append(
            {
                "threshold": threshold,
                "reject_in": reject_in,
                "pass_hard": pass_hard,
                "pass_easy": pass_easy,
            }
        )
        print(
            f"{threshold:>8.2f}{reject_in:>7}/{len(in_all):<3}"
            f"{pass_hard:>8}/{len(scores('HARD_NEG')):<3}"
            f"{pass_easy:>8}/{len(scores('EASY_NEG')):<3}"
        )

    guard_violations = [value for value in in_all if value < spec.reranker.score_threshold]
    print(
        f"\n当前空召回保护（{spec.reranker.score_threshold}）在域内问题上的误拒："
        f"{len(guard_violations)}/{len(in_all)}"
    )
    if guard_violations:
        print(f"  被误拒的域内问题最低分：{min(guard_violations):.4f}")

    out = Path(args.json)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(
            {
                "tenant": args.tenant,
                "kb": args.kb,
                "score_threshold": spec.reranker.score_threshold,
                "coverage_threshold": spec.reranker.coverage_threshold,
                "summary": {
                    "in_min": in_min,
                    "in_median": _percentile(in_all, 0.5),
                    "neg_max": neg_max,
                    "hit3": hit_rate,
                    "overlap": neg_max >= in_min,
                },
                "sweep": sweep,
                "rows": rows,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"\n明细已写入 {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
