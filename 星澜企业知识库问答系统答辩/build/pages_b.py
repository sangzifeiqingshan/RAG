"""P9-P15：关键决策、性能、评测、界面、工程、教训、总结。"""

from __future__ import annotations

from base import (
    BLUE,
    GREY,
    INK,
    LIGHT,
    LINE,
    MID,
    MUTE,
    NAVY,
    PALE,
    RED,
    SUB,
    WHITE,
    YELLOW,
    arrow_right,
    bullets,
    card,
    hline,
    numbox,
    page_base,
    page_title,
    px,
    rect,
    rich,
    tag,
    text,
)

ASSETS = "assets"


# ---------------------------------------------------------------- P9 决策
def p9_decisions(slide):
    page_base(slide, "02  方案 · 设计取舍", 9)
    page_title(slide, "四个取舍，决定了这套系统能不能进企业")

    cols = [("决策点", 190), ("备选方案", 330), ("选择", 200), ("理由", 480)]
    x0, y0 = 40, 154
    rect(slide, x0, y0, 1200, 46, fill=NAVY)
    cx = x0
    for name, w in cols:
        text(slide, cx + 20, y0 + 13, w - 30, 22, name, size=16, color=WHITE, bold=True)
        cx += w

    rows = [
        ("分块策略", "定长切块 / 父子分块", "父子分块", "检索要精确、生成要完整，单层分块必然二选一"),
        ("检索方式", "纯向量 / 混合检索", "混合 + RRF", "中文制度语料里编号与改写各占一半，单路一定漏"),
        ("幻觉控制", "提示词约束 / 检索层拒答", "双层", "提示词管不住模型编造，必须有检索层的硬闸"),
        ("部署形态", "纯云 API / 全本地部署", "混合", "向量与精排本地跑省成本、数据不出域；生成用云模型保质量"),
    ]
    y = y0 + 46
    for i, row in enumerate(rows):
        fill = WHITE if i % 2 == 0 else PALE
        rect(slide, x0, y, 1200, 86, fill=fill)
        hline(slide, x0, y + 86, 1200, LINE, 1)
        cx = x0
        for j, (val, (name, w)) in enumerate(zip(row, cols)):
            if j == 2:
                text(slide, cx + 20, y + 30, w - 40, 26, val, size=17, color=BLUE, bold=True)
            elif j == 0:
                text(slide, cx + 20, y + 30, w - 30, 26, val, size=17, color=INK, bold=True)
            else:
                text(slide, cx + 20, y + 22, w - 40, 48, val, size=16, color=SUB, line=1.45)
            cx += w
        y += 86

    rect(slide, 40, 566, 1200, 66, fill=LIGHT, radius=0.1)
    rich(
        slide,
        64,
        580,
        1150,
        44,
        [
            ("每个选择都是被真实失败推着做的——", SUB, False),
            ("不是选型时拍脑袋，也不是为了堆技术点。", NAVY, True),
        ],
        size=18,
    )


# ---------------------------------------------------------------- P10 性能
def p10_perf(slide):
    page_base(slide, "03  验证 · 性能", 10)
    page_title(slide, "先分段计时，再改；否则只是在猜哪里慢")

    text(slide, 40, 150, 800, 22, "同一批问题，优化前后对照（灰色为优化前，蓝色为优化后）", size=15, color=MUTE)

    rows = [
        ("BM25 召回", 630, 1, "630 → 1 ms", "-99.8%"),
        ("多跳判定", 2900, 0, "2900 → 0 ms", "-100%"),
        ("检索总耗时", 870, 384, "870 → 384 ms", "-56%"),
        ("首字时延 TTFT", 2500, 1985, "2500 → 1985 ms", "-21%"),
        ("端到端总耗时", 8081, 3016, "8081 → 3016 ms", "-63%"),
        ("上下文 token", 6439, 4285, "6439 → 4285", "-33%"),
    ]

    y = 192
    for label, before, after, val, drop in rows:
        text(slide, 40, y + 6, 168, 24, label, size=16, color=INK, bold=True)
        # 灰色全长条代表优化前
        rect(slide, 216, y + 4, 360, 22, fill=GREY, radius=0.3)
        ratio = after / before if before else 0
        rect(slide, 216, y + 4, max(5, 360 * ratio), 22, fill=BLUE, radius=0.3)
        text(slide, 590, y + 4, 150, 24, val, size=15, color=SUB)
        text(slide, 742, y + 4, 80, 24, drop, size=15, color=RED, bold=True, align="right")
        y += 58

    # 右：洞察
    rect(slide, 880, 192, 320, 300, fill=PALE, line_color=LIGHT, radius=0.05)
    text(slide, 902, 206, 280, 22, "四个改动", size=17, color=BLUE, bold=True)
    hline(slide, 902, 236, 60, MID, 2)
    items = [
        "BM25 索引跨请求复用",
        "多跳加规则闸 + 快模型",
        "上下文 3-gram 去重",
        "全通道分帧推送",
    ]
    iy = 252
    for it in items:
        rect(slide, 902, iy + 7, 6, 6, fill=BLUE)
        text(slide, 918, iy, 260, 22, it, size=15, color=SUB)
        iy += 32
    hline(slide, 902, 388, 276, LINE, 1)
    text(
        slide,
        902,
        402,
        276,
        76,
        "收益最大的两处都不是换模型，\n而是消除重复劳动。",
        size=15,
        color=NAVY,
        bold=True,
        line=1.5,
    )

    rect(slide, 40, 552, 820, 80, fill=WHITE, line_color=LINE, radius=0.08)
    text(slide, 62, 566, 780, 56, "分段计时暴露的两个刺眼数字：BM25 每次请求重建索引 400–630ms；多跳判定每次白等一次大模型 700–2900ms。两者都不是“模型慢”，是“重复做同一件事”。", size=16, color=SUB, line=1.55)

    rect(slide, 880, 512, 320, 120, fill=NAVY, radius=0.06)
    text(slide, 902, 526, 280, 20, "首字中位", size=13, color=LIGHT)
    rich(slide, 902, 548, 280, 60, [("1985", WHITE, True), (" ms", LIGHT, True)], size=42)


# ---------------------------------------------------------------- P11 评测
def p11_eval(slide):
    page_base(slide, "03  验证 · 评测", 11)
    page_title(slide, "改快了有没有改差，用 50 条样本回答")

    # 左窄栏结论
    rect(slide, 40, 152, 246, 448, fill=NAVY, radius=0.04)
    text(slide, 62, 172, 210, 20, "结 论", size=13, color=LIGHT, bold=True)
    text(slide, 62, 200, 204, 130, "六项指标\n全部达标", size=26, color=WHITE, bold=True, line=1.45)
    hline(slide, 62, 340, 56, MID, 2)
    text(
        slide,
        62,
        362,
        204,
        120,
        "其中负例拒答率 0.95 未满分，是“部分覆盖”难例，没有为它单独调提示词。",
        size=14,
        color=LIGHT,
        line=1.6,
    )
    hline(slide, 62, 496, 204, MID, 1)
    text(slide, 62, 512, 204, 18, "评测入口", size=12, color=MUTE)
    text(slide, 62, 536, 204, 44, "scripts/eval.py\n--limit 50 --full", size=12, color=WHITE, line=1.5)

    # 右侧指标表
    cols = [("指标", 320), ("实测", 190), ("目标", 190), ("判定", 224)]
    x0, y0 = 310, 152
    rect(slide, x0, y0, 924, 44, fill=NAVY)
    cx = x0
    for name, w in cols:
        text(slide, cx + 18, y0 + 12, w - 28, 22, name, size=15, color=WHITE, bold=True)
        cx += w

    rows = [
        ("context_recall", "1.0000", ">= 0.85", "达标"),
        ("citation_accuracy", "1.0000", ">= 0.90", "达标"),
        ("domain_refusal_rate", "0.0000", "<= 0.15", "达标"),
        ("negative_refusal_rate", "0.9500", ">= 0.90", "达标"),
        ("faithfulness", "1.0000", ">= 0.85", "达标"),
        ("p95 延迟（秒）", "5.85", "<= 8.0", "达标"),
    ]
    y = y0 + 44
    for i, (name, val, target, verdict) in enumerate(rows):
        rect(slide, x0, y, 924, 66, fill=WHITE if i % 2 == 0 else PALE)
        hline(slide, x0, y + 66, 924, LINE, 1)
        text(slide, x0 + 18, y + 21, 300, 24, name, size=16, color=INK)
        text(slide, x0 + 18 + 320, y + 19, 160, 26, val, size=18, color=NAVY, bold=True)
        text(slide, x0 + 18 + 510, y + 21, 160, 24, target, size=15, color=SUB)
        text(slide, x0 + 18 + 700, y + 21, 180, 24, verdict, size=15, color=BLUE, bold=True)
        y += 66

    text(
        slide,
        40,
        618,
        1200,
        30,
        "样本构成：域内 30 条 + 难负例 10 条 + 无关负例 10 条；三类都覆盖，才测得出“该答的答了、该拒的拒了”。",
        size=15,
        color=MUTE,
    )


# ---------------------------------------------------------------- P12 界面
def p12_ui(slide):
    page_base(slide, "03  验证 · 产品", 12)
    page_title(slide, "从上传文档到拿到答案，五个页面走完")

    rect(slide, 40, 150, 720, 450, fill=WHITE, line_color=LINE, radius=0.03)
    slide.shapes.add_picture(f"{ASSETS}/03-kb-manage.png", px(46), px(156), px(708), px(438))

    pages = [
        ("登录 / 注册", "图形验证码，4 字段完成注册"),
        ("知识库管理", "多库、多文档、批量解析状态"),
        ("解析入库", "切块大小、重叠、稠密/混合模式"),
        ("分块预览", "逐块核对，可编辑可删除"),
        ("对话", "多库勾选、多模型、温度/topP/轮数"),
    ]
    y = 152
    for i, (name, note) in enumerate(pages):
        numbox(slide, 790, y + 2, 28, str(i + 1), fill=LIGHT, color=BLUE, font_size=14)
        text(slide, 830, y, 380, 24, name, size=18, color=NAVY, bold=True)
        text(slide, 830, y + 26, 380, 22, note, size=14, color=MUTE)
        y += 62

    rect(slide, 790, 480, 410, 126, fill=PALE, line_color=LIGHT, radius=0.06)
    text(slide, 812, 494, 366, 22, "一个交互判断", size=16, color=BLUE, bold=True)
    text(
        slide,
        812,
        522,
        366,
        72,
        "切块大小与检索模式不是摆设，它们直接决定召回质量——所以放在入库前，而不是藏在设置里。",
        size=14,
        color=SUB,
        line=1.55,
    )

    rect(slide, 40, 616, 1200, 32, fill=LIGHT, radius=0.3)
    rich(
        slide,
        64,
        621,
        1150,
        24,
        [("交互原则：", NAVY, True), ("参数前置、状态可见、错误可读——不让用户在黑箱里等。", SUB, False)],
        size=15,
    )


# ---------------------------------------------------------------- P13 工程
def p13_eng(slide):
    page_base(slide, "03  验证 · 工程", 13)
    page_title(slide, "316 个测试、三级权限、一块观测看板")

    # 左大卡：测试
    card(slide, 40, 152, 520, 448, fill=WHITE)
    rect(slide, 40, 152, 520, 4, fill=BLUE)
    text(slide, 62, 174, 400, 24, "测试与回归", size=19, color=BLUE, bold=True)
    rich(slide, 62, 208, 300, 80, [("316", NAVY, True)], size=64)
    text(slide, 62, 296, 400, 24, "条用例全部通过", size=17, color=SUB)

    stats = [("36", "个测试文件"), ("4559", "行测试代码"), ("0", "条 ruff 告警")]
    sy = 330
    for num, label in stats:
        rich(slide, 62, sy, 200, 44, [(num, NAVY, True), ("  " + label, MUTE, False)], size=24)
        sy += 50

    text(
        slide,
        62,
        484,
        470,
        96,
        "覆盖登录注册、文档解析入库、检索排序、引用解析、拒答判定、评测指标——每次改完先跑一遍，再谈效果。",
        size=15,
        color=SUB,
        line=1.55,
    )

    # 右上：权限
    card(slide, 590, 152, 650, 214, fill=PALE)
    text(slide, 612, 168, 300, 24, "权限：RBAC 三级角色", size=18, color=BLUE, bold=True)
    roles = [("admin", "系统管理员", "全部能力"), ("editor", "知识库编辑", "读写知识库"), ("user", "普通用户", "对话 + 只读")]
    ry = 204
    for code, name, scope in roles:
        tag(slide, 612, ry, code, size=13, fill=WHITE, color=NAVY)
        text(slide, 700, ry + 2, 130, 22, name, size=15, color=INK, bold=True)
        text(slide, 840, ry + 3, 200, 22, scope, size=14, color=SUB)
        ry += 44
    text(slide, 1080, 206, 140, 60, "5 个能力码\n接口 + 路由\n双层拦截", size=12, color=MUTE, line=1.5)

    # 右下：观测
    card(slide, 590, 384, 650, 216, fill=WHITE)
    text(slide, 612, 400, 300, 24, "观测：每次问答都留痕", size=18, color=BLUE, bold=True)
    metrics = [("首字时延", "用户真正等待的时间"), ("检索耗时", "链路里可优化的部分"), ("出字耗时", "端到端 − 首字"), ("拒答来源", "检索拦的还是模型拦的")]
    my = 436
    for i, (name, note) in enumerate(metrics):
        col = i % 2
        row = i // 2
        mx = 612 + col * 320
        yy = my + row * 56
        rect(slide, mx, yy + 6, 6, 6, fill=BLUE)
        text(slide, mx + 16, yy, 130, 22, name, size=15, color=INK, bold=True)
        text(slide, mx + 16, yy + 22, 280, 20, note, size=13, color=MUTE)

    rect(slide, 40, 616, 1200, 34, fill=LIGHT, radius=0.3)
    rich(
        slide,
        64,
        622,
        1150,
        24,
        [("可观测性不是加分项——", SUB, False), ("没有它，就无法判断“这次改动是改好了还是改坏了”。", NAVY, True)],
        size=16,
    )


# ---------------------------------------------------------------- P14 教训
def p14_lessons(slide):
    page_base(slide, "04  复盘", 14)
    page_title(slide, "三个坑，都出现在“看起来对”的地方")

    lessons = [
        (
            "指标口径错位",
            "同一个 refusal_rate 背了两个方向",
            "报告里出现“实测 0.60 对目标 0.15”这种无法解读的对比——两个方向相反的指标挤在一个名字里。",
            "拆成域内误拒率与负例拒答率，各自带方向与阈值，报告不再需要脚注。",
        ),
        (
            "评测脚本自己有 bug",
            "生成层拒答被当成“已回答”",
            "引用准确率被虚低到 0.71，负例拒答率也少算一截——脚本比系统更早说谎。",
            "用 is_refusal 判定生成层拒答；修正后引用准确率回到 1.00。",
        ),
        (
            "冷启动污染 p95",
            "首条样本耗时 31.7 秒",
            "模型首次加载权重的时间被算进指标，p95 直接顶到 31 秒，优化成果全被掩盖。",
            "评测前空跑预热并单独报告首条耗时，p95 回到 6.17 秒。",
        ),
    ]

    y = 150
    for i, (head, signal, symptom, fix) in enumerate(lessons):
        rect(slide, 40, y, 1200, 146, fill=WHITE if i % 2 == 0 else PALE, line_color=LINE, radius=0.05)
        rect(slide, 40, y, 4, 146, fill=BLUE)
        numbox(slide, 62, y + 22, 44, f"0{i + 1}", fill=BLUE, color=WHITE, font_size=17)
        text(slide, 122, y + 20, 400, 28, head, size=22, color=NAVY, bold=True)
        text(slide, 122, y + 54, 400, 46, signal, size=15, color=RED, line=1.4)

        text(slide, 548, y + 20, 300, 20, "现象", size=13, color=MUTE, bold=True)
        text(slide, 548, y + 44, 300, 88, symptom, size=14, color=SUB, line=1.5)

        arrow_right(slide, 864, y + 66, 30, 14, MID)

        text(slide, 918, y + 20, 300, 20, "修正", size=13, color=MUTE, bold=True)
        text(slide, 918, y + 44, 300, 88, fix, size=14, color=SUB, line=1.5)

        y += 158

    rich(
        slide,
        40,
        626,
        1200,
        24,
        [
            ("三个坑的共同点：", NAVY, True),
            ("指标在说谎，而它们都不会让系统报错——所以矛盾出现时必须查到底，不能挑一个信。", SUB, False),
        ],
        size=15,
    )


# ---------------------------------------------------------------- P15 总结
def p15_end(slide):
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = WHITE
    rect(slide, 0, 0, 1280, 8, fill=NAVY)
    hline(slide, 40, 662, 1200, LINE, 1)
    text(slide, 40, 670, 600, 20, "星澜企业知识库问答系统 · 项目答辩", size=13, color=MUTE)
    rich(slide, 1120, 670, 80, 20, [("15", BLUE, True), (" / 15", MUTE, False)], size=14, align="right")

    text(slide, 40, 96, 300, 22, "04  总结", size=14, color=MUTE, bold=True)

    # 中央金句
    text(
        slide,
        140,
        168,
        1000,
        50,
        "答案有出处，拒答有依据，慢的地方量得清。",
        size=40,
        color=NAVY,
        bold=True,
        align="center",
        line=1.4,
    )
    hline(slide, 590, 244, 100, BLUE, 3)

    text(
        slide,
        190,
        268,
        900,
        32,
        "这是我对“企业级 RAG”的理解，也是这套系统每条链路的设计依据。",
        size=18,
        color=SUB,
        align="center",
    )

    # 三条展望
    outlook = [
        ("检索侧", "引入查询改写与自适应多跳", "让“该不该再查一次”由证据决定，而不是规则"),
        ("生成侧", "换更快模型做 A/B", "在质量不降的前提下压首字时延"),
        ("运营侧", "把“建议补问答对”做成闭环", "让高频问题自动沉淀为标准答案"),
    ]
    x = 40
    for i, (tag_name, head, note) in enumerate(outlook):
        rect(slide, x, 344, 380, 156, fill=PALE, line_color=LIGHT, radius=0.05)
        text(slide, x + 24, 362, 100, 20, tag_name, size=13, color=BLUE, bold=True)
        text(slide, x + 24, 388, 336, 52, head, size=19, color=NAVY, bold=True, line=1.4)
        text(slide, x + 24, 448, 336, 44, note, size=14, color=SUB, line=1.5)
        x += 400

    # 收尾承诺
    rect(slide, 40, 540, 1200, 76, fill=NAVY, radius=0.06)
    text(
        slide,
        68,
        556,
        1140,
        48,
        "现场可以指定任意制度类问题实测——包括它答不出来的那些。",
        size=21,
        color=WHITE,
        bold=True,
        line=1.4,
    )
