"""P1-P8：封面、痛点、定位、架构、入库、检索、可信、秒回。"""

from __future__ import annotations

from base import (
    BLUE,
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
    arrow_down,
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
    vline,
)

ASSETS = "assets"


# ---------------------------------------------------------------- P1 封面
def p1_cover(slide):
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = WHITE

    rect(slide, 0, 0, 1280, 10, fill=NAVY)
    rect(slide, 0, 10, 1280, 2, fill=BLUE)

    text(slide, 40, 44, 500, 22, "星澜科技 · 企业知识工程", size=15, color=SUB)
    text(slide, 980, 44, 260, 22, "RAG 项目实战 · 课程答辩", size=15, color=MUTE, align="right")

    # 英文长标题（学术论文式）
    text(
        slide,
        40,
        132,
        720,
        26,
        "ENTERPRISE  KNOWLEDGE  QA  SYSTEM",
        size=15,
        color=MID,
        bold=True,
    )

    # 中文主标两行
    text(slide, 40, 172, 760, 80, "星澜企业知识库", size=66, color=NAVY, bold=True, line=1.15)
    text(slide, 40, 252, 760, 80, "问答系统", size=66, color=NAVY, bold=True, line=1.15)

    hline(slide, 40, 356, 96, BLUE, 3)
    text(slide, 40, 378, 740, 34, "从散落文档到可对话的知识资产", size=27, color=SUB)

    text(
        slide,
        40,
        428,
        700,
        52,
        "混合检索 · 引用溯源 · 证据不足即拒答\n面向企业内部制度与产品知识的问答系统",
        size=18,
        color=MUTE,
        line=1.6,
    )

    # 底部信息条
    hline(slide, 40, 566, 1200, LINE, 1)
    text(slide, 40, 584, 300, 22, "汇报人：刘成龙", size=16, color=INK)
    text(slide, 320, 584, 420, 22, "AI 大模型就业班 · RAG 实战项目", size=16, color=SUB)
    text(slide, 1040, 584, 200, 22, "2026 年 10 月", size=16, color=MUTE, align="right")

    # 右侧：从文档到答案的极简路径（atmosphere）
    nodes = [
        ("47 份企业文档", "员工手册 / 报销制度 / 产品 FAQ"),
        ("解析与分块", "父子分块 · 双索引写入 Milvus"),
        ("三路召回 + 精排", "稠密 / 稀疏 / BM25 → RRF"),
        ("有出处的答案", "引用可回查 · 无证据即拒答"),
    ]
    ny = 138
    for i, (title, sub) in enumerate(nodes):
        rect(slide, 806, ny, 434, 78, fill=PALE, line_color=LIGHT, line_w=1, radius=0.1)
        rect(slide, 806, ny, 4, 78, fill=BLUE if i == 3 else MID)
        text(slide, 828, ny + 15, 390, 24, title, size=20, color=NAVY, bold=True)
        text(slide, 828, ny + 44, 390, 22, sub, size=14, color=MUTE)
        if i < len(nodes) - 1:
            arrow_down(slide, 1013, ny + 84, 16, MID)
        ny += 104


# ---------------------------------------------------------------- P2 痛点
def p2_pain(slide):
    page_base(slide, "01  背景 · 用户与问题", 2)
    page_title(slide, "三类人，同一个困境：知识在，却查不到、也不敢信")

    items = [
        (
            "新员工",
            "01",
            "入职第一周，制度只能靠问人",
            "员工手册、财务报销、数据安全散在 47 份文档里。不知道“该问谁、去哪查”，只能打断老员工；同一个问题，三个人三种口径。",
        ),
        (
            "一线客服",
            "02",
            "退款、保修、参数，每天被问几十遍",
            "客服与售后反复解释同一批答案。重复劳动之外还有风险：说错一句退款时效，就是一次客诉。",
        ),
        (
            "管理者",
            "03",
            "经营分析写完即归档，想找结论只能翻文件",
            "项目复盘、年度经营分析沉在系统里。要引用一个结论，只能逐个打开文件找，等于没有沉淀。",
        ),
    ]
    y = 168
    for who, num, head, body in items:
        numbox(slide, 40, y + 2, 38, num, fill=LIGHT, color=BLUE, font_size=16)
        tw = tag(slide, 96, y + 1, who, size=12, fill=LIGHT, color=BLUE)
        text(slide, 96 + tw + 12, y, 470, 30, head, size=21, color=INK, bold=True)
        text(slide, 96, y + 36, 664, 76, body, size=18, color=SUB, line=1.55)
        y += 142

    # 右：深蓝实色卡（全篇第 1 张）
    rect(slide, 800, 162, 440, 432, fill=NAVY, radius=0.05)
    text(slide, 832, 196, 380, 22, "核 心 判 断", size=14, color=LIGHT, bold=True)
    hline(slide, 832, 228, 60, MID, 2)
    text(slide, 832, 250, 380, 96, "问题不在没有知识", size=27, color=WHITE, bold=True, line=1.35)
    text(
        slide,
        832,
        348,
        380,
        96,
        "而在知识无法被检索，\n也无法被信任。",
        size=27,
        color=WHITE,
        bold=True,
        line=1.35,
    )
    hline(slide, 832, 466, 376, MID, 1)
    text(
        slide,
        832,
        486,
        376,
        84,
        "这决定了方案必须同时解决两件事：\n找得到，并且敢相信。",
        size=18,
        color=LIGHT,
        line=1.6,
    )

    rect(slide, 40, 612, 1200, 40, fill=LIGHT, radius=0.4)
    rich(
        slide,
        64,
        620,
        1160,
        26,
        [
            ("系统要解决的就三件事：", SUB, False),
            ("查得到、问得快、敢相信", NAVY, True),
            ("——分别对应检索、问答对与缓存、引用与拒答。", SUB, False),
        ],
        size=19,
    )


# ---------------------------------------------------------------- P3 定位
def p3_position(slide):
    page_base(slide, "01  背景 · 定位", 3)
    page_title(slide, "不是通用聊天机器人，是企业内部的问答入口")

    # 左：深蓝竖栏（第 2 张深蓝卡）
    rect(slide, 40, 152, 356, 468, fill=NAVY, radius=0.04)
    text(slide, 68, 184, 300, 20, "P O S I T I O N", size=13, color=LIGHT, bold=True)
    text(
        slide,
        68,
        216,
        300,
        240,
        "让员工用自然语言\n提问，秒级拿到\n有出处的答案。",
        size=28,
        color=WHITE,
        bold=True,
        line=1.5,
    )
    hline(slide, 68, 470, 60, MID, 2)
    text(
        slide,
        68,
        492,
        300,
        100,
        "替代翻文档、问人、\n在群里等回复。",
        size=18,
        color=LIGHT,
        line=1.6,
    )

    # 右：三类场景 → 各自被什么解决
    text(slide, 424, 154, 160, 20, "谁在用", size=13, color=MUTE, bold=True)
    text(slide, 594, 154, 300, 20, "他们的典型问题", size=13, color=MUTE, bold=True)
    text(slide, 924, 154, 300, 20, "系统怎么解决", size=13, color=MUTE, bold=True)
    hline(slide, 424, 180, 816, LINE, 1)

    rows = [
        (
            "人力资源 / 全体员工",
            "员工手册 · 财务报销 · 数据安全",
            "年假怎么算、报销标准多少、请假走什么流程、数据能不能外发",
            "制度统一入库，三路召回后精排；答案带条文出处，新人自查不用问人",
        ),
        (
            "客服 / 售后",
            "退款 SOP · 产品 FAQ · 采购合同",
            "退款几天到账、保修多久、这款产品的参数是多少",
            "60 条问答对 + 语义缓存，高频问题百毫秒返回人工审核过的标准答案",
        ),
        (
            "管理层",
            "年度经营分析 · 项目复盘纪要",
            "去年经营情况如何、上次复盘得出什么结论",
            "跨文档召回 + 父块上下文，结论按段落溯源，可直接引用到汇报里",
        ),
    ]
    y = 196
    for dept, corpus, q, fix in rows:
        text(slide, 424, y, 165, 26, dept, size=17, color=BLUE, bold=True)
        text(slide, 424, y + 27, 160, 44, corpus, size=10.5, color=MUTE, line=1.45)
        text(slide, 594, y, 315, 76, q, size=16, color=INK, line=1.5)
        text(slide, 924, y, 300, 90, fix, size=14, color=SUB, line=1.55)
        hline(slide, 424, y + 106, 816, LINE, 1)
        y += 118

    rect(slide, 424, 556, 816, 80, fill=PALE, radius=0.08)
    rect(slide, 424, 556, 4, 80, fill=BLUE)
    text(
        slide,
        448,
        568,
        770,
        58,
        "三类人问法完全不同，但需求是同一个：\n不想学检索语法，只想问一句话，拿到一个能核查的答案。",
        size=16,
        color=SUB,
        line=1.6,
    )


# ---------------------------------------------------------------- P4 架构
def p4_arch(slide):
    page_base(slide, "02  方案", 4)
    page_title(slide, "四层链路，每一层都能单独降级")

    layers = [
        ("数据接入层", ["多格式解析", "父子分块", "双索引写入", "批量入库"], "PDF / PPT / Markdown / 图片 → 子块建索引、父块送模型"),
        ("索引检索层", ["稠密召回", "稀疏召回", "BM25", "RRF + 精排"], "三路并行召回，融合后用交叉编码器逐对打分"),
        ("生成编排层", ["意图路由", "上下文压缩", "流式生成", "引用 / 拒答"], "证据够就答、不够就拒，答案带 [[n]] 可回查"),
        ("评测反馈层", ["Golden Set", "六项指标", "阈值调参", "观测看板"], "每次改动跑回归，用数据判断“改快了有没有改差”"),
    ]

    y = 158
    for i, (name, mods, note) in enumerate(layers):
        rect(slide, 40, y, 150, 68, fill=NAVY if i % 2 == 0 else BLUE, radius=0.1)
        text(slide, 40, y + 12, 150, 22, f"L{i + 1}", size=13, color=LIGHT, align="center", bold=True)
        text(slide, 40, y + 34, 150, 26, name, size=17, color=WHITE, align="center", bold=True)

        rect(slide, 202, y, 1038, 68, fill=PALE, line_color=LIGHT, radius=0.08)
        mx = 218
        for m in mods:
            rect(slide, mx, y + 15, 150, 38, fill=WHITE, line_color=LINE, radius=0.2)
            text(slide, mx, y + 23, 150, 24, m, size=15, color=NAVY, align="center")
            mx += 162
        text(
            slide,
            218 + 162 * len(mods) - 6,
            y + 12,
            1038 - (162 * len(mods)) - 14,
            44,
            note,
            size=13,
            color=MUTE,
            line=1.45,
            anchor="middle",
        )

        if i < 3:
            arrow_down(slide, 107, y + 72, 14, MID)
        y += 86

    # 下方两卡
    card(slide, 40, 506, 580, 126, fill=WHITE)
    text(slide, 60, 518, 300, 22, "关键选型", size=17, color=BLUE, bold=True)
    bullets(
        slide,
        60,
        548,
        540,
        ["bge-m3 稠密 + 稀疏（同一模型两用）", "bge-reranker-v2-m3 做交叉编码精排", "Milvus 双索引，本地部署不出域"],
        size=15,
        gap=4,
    )

    card(slide, 640, 506, 600, 126, fill=WHITE)
    text(slide, 660, 518, 300, 22, "每层的兜底", size=17, color=BLUE, bold=True)
    bullets(
        slide,
        660,
        548,
        560,
        ["BM25 不可用 → 走纯向量召回", "精排超时 → 用 RRF 融合分截断", "生成失败 → 仍返回引用，可人工核对"],
        size=15,
        gap=4,
    )

    text(slide, 40, 640, 1200, 20, "分层不是为了好看，是为了某一条路坏掉时，系统还能给出“次优但可解释”的结果。", size=15, color=MUTE)


# ---------------------------------------------------------------- P5 入库
def p5_ingest(slide):
    page_base(slide, "02  方案 · 数据接入", 5)
    page_title(slide, "子块建索引保精度，父块送模型保完整")

    steps = [
        ("01", "多格式解析", "PDF / PPT / Markdown / 图片", "图片走多模态 caption 转成可检索文本，避免“图里的参数查不到”"),
        ("02", "父子分块", "子块 256 · 父块 1024 token", "子块做向量索引保证召回精度，命中后回溯父块保证上下文完整"),
        ("03", "双索引写入", "稠密 1024 维 + 稀疏权重", "同一份 bge-m3 编码出两种表示，语义与关键词各取所长"),
        ("04", "入库可管理", "分块可编辑可删除", "解析结果可逐块核对，改错不用整篇重来"),
    ]
    x = 40
    for i, (num, head, sub, note) in enumerate(steps):
        rect(slide, x, 158, 268, 74, fill=PALE, line_color=LINE, radius=0.12)
        rect(slide, x, 158, 4, 74, fill=BLUE)
        text(slide, x + 20, 168, 30, 22, num, size=14, color=BLUE, bold=True)
        text(slide, x + 58, 166, 200, 26, head, size=20, color=NAVY, bold=True)
        text(slide, x + 58, 196, 200, 22, sub, size=13, color=MUTE)
        text(slide, x + 4, 246, 260, 76, note, size=15, color=SUB, line=1.5)
        if i < 3:
            arrow_right(slide, x + 272, 190, 22, 12, MID)
        x += 296

    # 数据锚点
    stats = [
        ("3", "个", "知识库", "制度 / 产品 / 经营"),
        ("47", "篇", "企业文档", "PDF / PPT / Markdown / 图片"),
        ("420", "个", "子块索引", "平均 256 token"),
        ("546", "个", "父块上下文", "平均 1024 token"),
    ]
    sx = 40
    for num, unit, label, note in stats:
        rich(slide, sx, 352, 190, 66, [(num, NAVY, True), (f" {unit}", BLUE, True)], size=46)
        text(slide, sx, 420, 190, 24, label, size=17, color=INK, bold=True)
        text(slide, sx, 446, 190, 40, note, size=13, color=MUTE, line=1.4)
        sx += 200

    # 解析页截图（真实证据）
    rect(slide, 880, 348, 340, 212, fill=WHITE, line_color=LINE, radius=0.04)
    slide.shapes.add_picture(f"{ASSETS}/04-parse.png", px(886), px(354), px(328), px(200))
    text(slide, 880, 566, 340, 20, "解析入库页：切块参数与检索模式在入库前确定", size=13, color=MUTE)

    # 参数为什么这么定
    rect(slide, 40, 500, 790, 84, fill=PALE, line_color=LIGHT, radius=0.06)
    text(slide, 62, 512, 240, 20, "为什么是 256 / 1024", size=14, color=BLUE, bold=True)
    text(
        slide,
        62,
        536,
        746,
        40,
        "子块再大，向量会把多个主题混在一起，召回就不准；父块再小，命中后送进模型的上下文会断裂。256 / 1024 是实测下的折中。",
        size=14,
        color=SUB,
        line=1.45,
    )

    rect(slide, 40, 596, 1200, 52, fill=LIGHT, radius=0.1)
    rich(
        slide,
        64,
        610,
        1150,
        34,
        [
            ("父子分块解决的是“检索要精确、生成要完整”这对矛盾——", SUB, False),
            ("单层分块必然二选一。", NAVY, True),
        ],
        size=18,
    )


# ---------------------------------------------------------------- P6 检索
def p6_retrieve(slide):
    page_base(slide, "02  方案 · 核心链路", 6)
    page_title(slide, "三路召回，一次精排，把“找得到”做成流水线")

    # 左：纵向管线
    rect(slide, 40, 156, 720, 50, fill=WHITE, line_color=BLUE, radius=0.1)
    rich(
        slide,
        64,
        169,
        680,
        26,
        [("用户问题  ", MUTE, False), ("“年假是怎么算的”", NAVY, True)],
        size=19,
    )

    recalls = [
        ("稠密向量", "语义相近", "“年假怎么算” ↔ “带薪年休假天数”"),
        ("稀疏向量", "关键词权重", "制度编号、专有名词不丢"),
        ("BM25", "字面命中", "精确措辞直接对齐"),
    ]
    rx = 40
    for name, sub, note in recalls:
        rect(slide, rx, 226, 226, 66, fill=PALE, line_color=LIGHT, radius=0.1)
        text(slide, rx + 16, 236, 190, 24, name, size=18, color=NAVY, bold=True)
        text(slide, rx + 16, 262, 190, 22, sub, size=14, color=BLUE)
        rx += 247
    for cx in (147, 394, 641):
        arrow_down(slide, cx, 296, 12, MID)

    rect(slide, 40, 322, 720, 46, fill=LIGHT, radius=0.16)
    rich(
        slide,
        40,
        334,
        720,
        24,
        [("RRF 融合", NAVY, True), ("   按排名倒数合并，避开不同分数量纲不可比的问题", SUB, False)],
        size=17,
        align="center",
    )
    arrow_down(slide, 394, 372, 12, MID)

    rect(slide, 40, 398, 720, 46, fill=LIGHT, radius=0.16)
    rich(
        slide,
        40,
        410,
        720,
        24,
        [("交叉编码器精排", NAVY, True), ("   bge-reranker-v2-m3 对 top-20 逐对打分", SUB, False)],
        size=17,
        align="center",
    )
    arrow_down(slide, 394, 448, 12, MID)

    rect(slide, 40, 474, 720, 50, fill=WHITE, line_color=BLUE, radius=0.1)
    rich(
        slide,
        40,
        487,
        720,
        26,
        [("Top-K 上下文", NAVY, True), ("   → 送生成层，带引用编号", SUB, False)],
        size=18,
        align="center",
    )

    # 右：指标与判断
    rect(slide, 790, 156, 410, 108, fill=PALE, line_color=LIGHT, radius=0.08)
    text(slide, 812, 168, 200, 20, "检索耗时（实测）", size=14, color=MUTE)
    rich(slide, 812, 190, 380, 54, [("335", NAVY, True), ("–", SUB, False), ("384", NAVY, True), (" ms", BLUE, True)], size=38)
    text(slide, 812, 244, 380, 18, "优化前 810–870 ms", size=13, color=RED)

    rect(slide, 790, 278, 410, 168, fill=WHITE, line_color=LINE, radius=0.06)
    text(slide, 812, 290, 300, 22, "为什么必须是三路", size=17, color=BLUE, bold=True)
    text(
        slide,
        812,
        322,
        366,
        112,
        "中文制度语料里，语义路会漏掉制度编号与专有名词，关键词路会漏掉同义改写。\n单路召回在真实提问上一定会漏，只是漏得隐蔽。",
        size=15,
        color=SUB,
        line=1.55,
    )

    rect(slide, 790, 452, 410, 80, fill=WHITE, line_color=RED, radius=0.1)
    text(slide, 812, 466, 366, 56, "单路召回的漏，用户看不出来——它只会表现为“答得不准”。", size=15, color=SUB, line=1.5)

    rect(slide, 40, 546, 1160, 84, fill=NAVY, radius=0.06)
    text(
        slide,
        68,
        562,
        1104,
        56,
        "精排不是“再加一层模型”，而是把召回阶段的排名噪声压掉：\n候选 20 条里，最终进 prompt 的通常只有 4–5 条。",
        size=18,
        color=WHITE,
        line=1.55,
    )


# ---------------------------------------------------------------- P7 可信
def p7_trust(slide):
    page_base(slide, "02  方案 · 可信生成", 7)
    page_title(slide, "答案里每个 [[n]] 都能点开原文核对")

    rect(slide, 40, 152, 700, 444, fill=WHITE, line_color=LINE, radius=0.03)
    slide.shapes.add_picture(f"{ASSETS}/02-chat.png", px(46), px(158), px(688), px(430))
    text(slide, 40, 602, 700, 20, "对话页实拍：答案带引用角标，底部标注引用覆盖率与耗时", size=13, color=MUTE)

    mech = [
        ("引用可回查", "模型输出 [[n]]，后端解析映射到具体父块，前端点击直接定位原文段落，不是“仅供参考”。"),
        ("证据不足即拒答", "检索分低于阈值时明确回“当前知识库中没有找到足以回答该问题的内容”，不进入生成。"),
        ("覆盖率可见", "每条答案给出引用覆盖率，低于阈值时标注“未完全溯源”，让人知道哪句是推断。"),
    ]
    y = 156
    for i, (head, body) in enumerate(mech):
        numbox(slide, 770, y + 2, 32, str(i + 1), fill=BLUE, font_size=15)
        text(slide, 816, y, 380, 26, head, size=21, color=NAVY, bold=True)
        text(slide, 816, y + 32, 384, 96, body, size=16, color=SUB, line=1.55)
        y += 152

    rect(slide, 40, 626, 1200, 30, fill=LIGHT, radius=0.3)
    rich(
        slide,
        64,
        630,
        1150,
        24,
        [("企业场景里，", SUB, False), ("答错比不答代价更高", RED, True), ("——所以拒答是一等功能，不是缺陷。", SUB, False)],
        size=17,
    )


# ---------------------------------------------------------------- P8 秒回
def p8_fast(slide):
    page_base(slide, "02  方案 · 响应通道", 8)
    page_title(slide, "60 条问答对 + 语义缓存，把高频问题压到百毫秒")

    text(slide, 40, 156, 600, 22, "同一句提问在不同通道上的等待时间（实测）", size=15, color=MUTE)

    bars = [
        ("语义缓存", 0, 6, "0 ms", "命中历史相似问题，直接复用答案", BLUE),
        ("问答对精确命中", 97, 60, "97 ms", "60 条人工审核问答对，直接返回", MID),
        ("问答对语义匹配", 664, 190, "664 ms", "向量匹配到相近问题后返回", MID),
        ("RAG 完整链路", 1985, 500, "1985 ms", "三路召回 + 精排 + 生成（首字）", MUTE),
    ]
    y = 196
    for label, ms, w, val, note, color in bars:
        text(slide, 40, y + 4, 148, 24, label, size=16, color=INK, bold=True)
        rect(slide, 196, y + 6, 500, 24, fill=PALE, radius=0.3)
        rect(slide, 196, y + 6, max(6, w), 24, fill=color, radius=0.3)
        text(slide, 196 + max(6, w) + 12, y + 4, 120, 24, val, size=17, color=color if color != MUTE else SUB, bold=True)
        text(slide, 40, y + 34, 700, 20, note, size=13, color=MUTE)
        y += 86

    rect(slide, 800, 152, 400, 226, fill=WHITE, line_color=LINE, radius=0.06)
    text(slide, 822, 166, 320, 22, "问答对从哪来", size=17, color=BLUE, bold=True)
    text(
        slide,
        822,
        200,
        356,
        160,
        "不是手写清单，而是从真实提问里长出来的：\n看板统计高频问题与低分问题，给出“建议补成问答对”榜单，运营确认后一键入库。",
        size=15,
        color=SUB,
        line=1.6,
    )

    rect(slide, 800, 390, 400, 184, fill=PALE, line_color=LIGHT, radius=0.06)
    text(slide, 822, 404, 340, 22, "一个容易忽略的细节", size=17, color=BLUE, bold=True)
    text(
        slide,
        822,
        438,
        356,
        120,
        "秒回通道原来是一帧把整段答案推出去，观感像“卡住后突然出现”。\n现在按 12–18ms 分帧推送，7–10 帧内完成，长答案自动加大块尺寸——秒回仍然是秒回。",
        size=15,
        color=SUB,
        line=1.6,
    )

    rect(slide, 40, 584, 1160, 52, fill=LIGHT, radius=0.12)
    rich(
        slide,
        64,
        598,
        1150,
        32,
        [
            ("企业内部提问高度重复——", SUB, False),
            ("缓存不是作弊，是对真实分布的适配", NAVY, True),
            ("，前提是答案经过人工审核。", SUB, False),
        ],
        size=17,
    )
