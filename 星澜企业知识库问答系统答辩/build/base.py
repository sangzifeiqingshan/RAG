"""生成《星澜企业知识库问答系统》答辩 PPT —— 学术风，1280x720。

设计依据：design-principle.academic.md
- 画布 1280x720，左右安全边距 40，内容区 y 148-660
- A2 页眉：浅顶条 + 深蓝分隔线
- 蓝族主色 #1E4FA8 / #0E3F8C，浅蓝 #E8EFF8 / #F0F5FC
- 正文 >=22px，卡内标题 >=24px，表格 18-22px
"""

from __future__ import annotations

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Pt

PX = 9525  # 1px = 9525 EMU (96dpi)

# ---- 色板 ----
BLUE = RGBColor(0x1E, 0x4F, 0xA8)
NAVY = RGBColor(0x0E, 0x3F, 0x8C)
LIGHT = RGBColor(0xE8, 0xEF, 0xF8)
PALE = RGBColor(0xF0, 0xF5, 0xFC)
MID = RGBColor(0x3D, 0x7B, 0xD9)
RED = RGBColor(0xD9, 0x53, 0x4F)
YELLOW = RGBColor(0xFF, 0xC1, 0x07)
INK = RGBColor(0x1A, 0x22, 0x30)
SUB = RGBColor(0x4A, 0x55, 0x68)
MUTE = RGBColor(0x8B, 0x97, 0xA8)
LINE = RGBColor(0xD6, 0xDC, 0xE5)
GREY = RGBColor(0xE5, 0xE9, 0xEF)  # 优化前对照条
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
BG = RGBColor(0xF7, 0xF9, 0xFC)

FONT = "微软雅黑"
SERIF = "Georgia"


def px(v: float) -> Emu:
    return Emu(int(v * PX))


def _set_font(run, name: str = FONT) -> None:
    run.font.name = name
    rPr = run._r.get_or_add_rPr()
    for tag in ("a:ea", "a:cs"):
        el = rPr.find(qn(tag))
        if el is None:
            el = rPr.makeelement(qn(tag), {})
            rPr.append(el)
        el.set("typeface", name)


def text(
    slide,
    x,
    y,
    w,
    h,
    content,
    size=22,
    color=INK,
    bold=False,
    align="left",
    line=1.45,
    anchor="top",
    font=FONT,
    space_after=0,
    italic=False,
):
    """单段落文本框。content 支持用 \\n 分多段。"""
    box = slide.shapes.add_textbox(px(x), px(y), px(w), px(h))
    tf = box.text_frame
    tf.word_wrap = True
    tf.margin_left = 0
    tf.margin_right = 0
    tf.margin_top = 0
    tf.margin_bottom = 0
    tf.vertical_anchor = {
        "top": MSO_ANCHOR.TOP,
        "middle": MSO_ANCHOR.MIDDLE,
        "bottom": MSO_ANCHOR.BOTTOM,
    }[anchor]

    lines = content.split("\n")
    for i, ln in enumerate(lines):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = {"left": PP_ALIGN.LEFT, "center": PP_ALIGN.CENTER, "right": PP_ALIGN.RIGHT}[align]
        p.line_spacing = line
        p.space_after = Pt(space_after)
        r = p.add_run()
        r.text = ln
        r.font.size = Pt(size * 0.75)
        r.font.bold = bold
        r.font.italic = italic
        r.font.color.rgb = color
        _set_font(r, font)
    return box


def rich(slide, x, y, w, h, parts, size=22, align="left", line=1.45):
    """单段落富文本：parts = [(文本, 颜色, 加粗), ...]"""
    box = slide.shapes.add_textbox(px(x), px(y), px(w), px(h))
    tf = box.text_frame
    tf.word_wrap = True
    tf.margin_left = 0
    tf.margin_right = 0
    tf.margin_top = 0
    tf.margin_bottom = 0
    p = tf.paragraphs[0]
    p.alignment = {"left": PP_ALIGN.LEFT, "center": PP_ALIGN.CENTER, "right": PP_ALIGN.RIGHT}[align]
    p.line_spacing = line
    for txt, color, bold in parts:
        r = p.add_run()
        r.text = txt
        r.font.size = Pt(size * 0.75)
        r.font.bold = bold
        r.font.color.rgb = color
        _set_font(r)
    return box


def rect(slide, x, y, w, h, fill=None, line_color=None, line_w=1, radius=0, shape=None):
    kind = shape or (MSO_SHAPE.ROUNDED_RECTANGLE if radius else MSO_SHAPE.RECTANGLE)
    s = slide.shapes.add_shape(kind, px(x), px(y), px(w), px(h))
    if radius and kind == MSO_SHAPE.ROUNDED_RECTANGLE:
        try:
            s.adjustments[0] = radius
        except Exception:
            pass
    if fill is None:
        s.fill.background()
    else:
        s.fill.solid()
        s.fill.fore_color.rgb = fill
    if line_color is None:
        s.line.fill.background()
    else:
        s.line.color.rgb = line_color
        s.line.width = Pt(line_w * 0.75)
    s.shadow.inherit = False
    s.text_frame.word_wrap = True
    return s


def hline(slide, x, y, w, color=LINE, weight=1):
    s = slide.shapes.add_connector(1, px(x), px(y), px(x + w), px(y))
    s.line.color.rgb = color
    s.line.width = Pt(weight * 0.75)
    return s


def vline(slide, x, y, h, color=LINE, weight=1):
    s = slide.shapes.add_connector(1, px(x), px(y), px(x), px(y + h))
    s.line.color.rgb = color
    s.line.width = Pt(weight * 0.75)
    return s


def arrow_down(slide, x, y, size=14, color=MID):
    s = slide.shapes.add_shape(MSO_SHAPE.ISOSCELES_TRIANGLE, px(x), px(y), px(size), px(size * 0.8))
    s.rotation = 180
    s.fill.solid()
    s.fill.fore_color.rgb = color
    s.line.fill.background()
    s.shadow.inherit = False
    return s


def arrow_right(slide, x, y, w=26, h=12, color=MID):
    s = slide.shapes.add_shape(MSO_SHAPE.RIGHT_ARROW, px(x), px(y), px(w), px(h))
    s.fill.solid()
    s.fill.fore_color.rgb = color
    s.line.fill.background()
    s.shadow.inherit = False
    return s


def page_base(slide, kicker: str, page_no: int, total: int = 15):
    """A2 页眉 + 页脚，返回内容区起点 y。"""
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = WHITE

    # A 页眉：浅顶条 + 深蓝分隔线
    rect(slide, 0, 0, 1280, 46, fill=PALE)
    text(slide, 40, 14, 700, 20, kicker, size=14, color=MUTE)
    text(slide, 1080, 14, 160, 20, "星澜科技 · 知识工程", size=14, color=MUTE, align="right")
    hline(slide, 0, 46, 1280, BLUE, 2)

    # D 页脚
    hline(slide, 40, 662, 1200, LINE, 1)
    text(slide, 40, 670, 600, 20, "星澜企业知识库问答系统 · 项目答辩", size=13, color=MUTE)
    rich(
        slide,
        1120,
        670,
        80,
        20,
        [(f"{page_no:02d}", BLUE, True), (f" / {total:02d}", MUTE, False)],
        size=14,
        align="right",
    )


def page_title(slide, title, y=64, size=33, w=1200, color=NAVY):
    text(slide, 40, y, w, 48, title, size=size, color=color, bold=True, line=1.2)


def card(slide, x, y, w, h, fill=PALE, line_color=LINE, radius=0.06):
    return rect(slide, x, y, w, h, fill=fill, line_color=line_color, line_w=1, radius=radius)


def tag(slide, x, y, label, w=None, size=14, fill=LIGHT, color=BLUE):
    w = w or max(64, len(label) * size + 26)
    rect(slide, x, y, w, 26, fill=fill, radius=0.5)
    text(slide, x, y + 3, w, 20, label, size=size, color=color, align="center", bold=True)
    return w


def numbox(slide, x, y, size, label, fill=BLUE, color=WHITE, font_size=None):
    rect(slide, x, y, size, size, fill=fill, radius=0.18)
    text(
        slide,
        x,
        y,
        size,
        size,
        label,
        size=font_size or int(size * 0.42),
        color=color,
        bold=True,
        align="center",
        anchor="middle",
    )


def bullets(slide, x, y, w, items, size=18, gap=9, color=SUB, dot=BLUE, line=1.45):
    """带小方块项目符号的段落列表，返回结束 y。"""
    cy = y
    for it in items:
        rect(slide, x, cy + 8, 6, 6, fill=dot)
        box = text(slide, x + 18, cy, w - 18, size * 1.5, it, size=size, color=color, line=line)
        cy += int(size * line * (1 + it.count("\n"))) + gap
    return cy
