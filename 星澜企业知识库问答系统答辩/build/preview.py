"""用 HTML 复刻各页版式，供视觉自检。

本机 PowerPoint 无法导出 PNG/PDF（连空白页都失败），因此把 base.py 的绘图调用
记录到内存，再渲染成 1:1 的 HTML —— 坐标、字号、行距与 PPTX 完全一致，
用来检查溢出、重叠与对齐。

用法：
    python preview.py            # 输出 preview/pNN.html + index.html
"""

from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

from pptx.enum.shapes import MSO_SHAPE  # noqa: E402

import base  # noqa: E402

W, H = 1280, 720


# ------------------------------------------------------------------ 记录容器
class _Holder:
    def __init__(self):
        self.rgb = None


class _LineFill:
    def background(self):
        pass


class _Line:
    def __init__(self):
        self.color = _Holder()
        self.width = None
        self.fill = _LineFill()


class _ShapeFill:
    def __init__(self, rec):
        self.rec = rec

    def solid(self):
        self.rec["fill_solid"] = True

    def background(self):
        self.rec["fill_solid"] = False

    @property
    def fore_color(self):
        return self.rec["fill_color"]


class _Shadow:
    def __init__(self):
        self.inherit = None


class _Adj(list):
    pass


class _RPr:
    def find(self, tag):
        return None

    def makeelement(self, tag, attrs):
        class _El:
            def set(self, k, v):
                pass

        return _El()

    def append(self, el):
        pass


class _R:
    def get_or_add_rPr(self):
        return _RPr()


class _Font:
    def __init__(self):
        self.name = None
        self.size = None
        self.bold = False
        self.italic = False
        self.color = _Holder()


class _Run:
    def __init__(self):
        self.text = ""
        self.font = _Font()
        self._r = _R()


class _Para:
    def __init__(self):
        self.runs = []
        self.alignment = None
        self.line_spacing = 1.0
        self.space_after = 0

    def add_run(self):
        r = _Run()
        self.runs.append(r)
        return r


class _TF:
    def __init__(self):
        self.paragraphs = [_Para()]
        self.word_wrap = True
        self.margin_left = 0
        self.margin_right = 0
        self.margin_top = 0
        self.margin_bottom = 0
        self.vertical_anchor = None

    def add_paragraph(self):
        p = _Para()
        self.paragraphs.append(p)
        return p


class _Rec:
    def __init__(self, kind, **kw):
        self.data = {"kind": kind, **kw}
        self.text_frame = _TF()
        self.fill = _ShapeFill(self.data)
        self.line = _Line()
        self.shadow = _Shadow()
        self.adjustments = _Adj([0.0])
        self.rotation = 0
        self.data["fill_solid"] = False
        self.data["fill_color"] = _Holder()
        self.data["line_color"] = self.line.color
        self.data["adj"] = self.adjustments
        self.data["rot"] = 0
        self.data["tf"] = self.text_frame


class _Pic:
    def __init__(self, path, x, y, w, h):
        self.path, self.x, self.y, self.w, self.h = path, x, y, h and y and w, h
        self.path, self.x, self.y, self.w, self.h = path, x, y, w, h


class _Shapes:
    def __init__(self, sink):
        self.sink = sink

    def add_textbox(self, x, y, w, h):
        rec = _Rec("textbox", x=x, y=y, w=w, h=h)
        self.sink.append(rec)
        return rec

    def add_shape(self, kind, x, y, w, h):
        rec = _Rec("shape", x=x, y=y, w=w, h=h, shape=kind)
        self.sink.append(rec)
        return rec

    def add_connector(self, ctype, x1, y1, x2, y2):
        rec = _Rec("line", x=x1, y=y1, w=x2 - x1, h=y2 - y1)
        self.sink.append(rec)
        return rec

    def add_picture(self, path, x, y, w, h):
        rec = _Pic(path, x, y, w, h)
        self.sink.append(rec)
        return rec


class _BgFill:
    def __init__(self, slide):
        self.slide = slide

    def solid(self):
        pass

    @property
    def fore_color(self):
        return self.slide._bg


class _Bg:
    def __init__(self, slide):
        self.fill = _BgFill(slide)


class MockSlide:
    def __init__(self):
        self.records = []
        self.shapes = _Shapes(self.records)
        self._bg = _Holder()
        self.background = _Bg(self)

    # 让 background.fill.fore_color.rgb 可写
    @property
    def bg(self):
        return self._bg.rgb


# ------------------------------------------------------------------ 渲染
def _hex(h):
    if h is None:
        return None
    return "#%02X%02X%02X" % (h[0], h[1], h[2])


def _css_color(holder):
    return _hex(holder.rgb) if holder is not None else None


def _esc(t):
    return (
        t.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("\n", "<br>")
    )


ALIGN = {1: "left", 2: "center", 3: "right", 4: "justify", None: "left"}


def _render_tf(rec):
    tf = rec.text_frame
    anchor = str(tf.vertical_anchor or "TOP")
    flex = "display:flex;flex-direction:column;justify-content:%s;" % (
        "center" if "MIDDLE" in anchor else ("flex-end" if "BOTTOM" in anchor else "flex-start")
    )
    inner = []
    for p in tf.paragraphs:
        if not p.runs:
            continue
        ls = p.line_spacing or 1.0
        al = ALIGN.get(p.alignment, "left")
        if p.alignment is not None and hasattr(p.alignment, "value"):
            al = {1: "left", 2: "center", 3: "right", 4: "justify"}.get(p.alignment.value, "left")
        runs = []
        maxsz = 12
        for r in p.runs:
            sz = r.font.size.pt if r.font.size is not None else 18
            maxsz = max(maxsz, sz)
            color = _css_color(r.font.color) or "#1A2230"
            style = (
                f"font-size:{sz * 4 / 3:.2f}px;"
                f"color:{color};"
                f"font-weight:{700 if r.font.bold else 400};"
                f"font-style:{'italic' if r.font.italic else 'normal'};"
            )
            runs.append(f'<span style="{style}">{_esc(r.text)}</span>')
        inner.append(
            f'<div style="text-align:{al};line-height:{ls * 1.2:.3f};'
            f'font-size:{maxsz * 4 / 3:.2f}px;'
            f'margin-bottom:{p.space_after:.1f}px;">{"".join(runs)}</div>'
        )
    if not inner:
        return ""
    return (
        f'<div style="position:absolute;left:{rec.data["x"]:.1f}px;top:{rec.data["y"]:.1f}px;'
        f'width:{rec.data["w"]:.1f}px;height:{rec.data["h"]:.1f}px;{flex}">{ "".join(inner) }</div>'
    )


def render(slide, out_html, title=""):
    bg = _css_color(slide._bg) or "#FFFFFF"
    parts = [
        '<div class="slide" style="background:%s">' % bg,
    ]
    for rec in slide.records:
        if isinstance(rec, _Pic):
            src = os.path.relpath(rec.path, os.path.dirname(out_html)).replace("\\", "/")
            parts.append(
                f'<img src="{src}" style="position:absolute;left:{rec.x:.1f}px;top:{rec.y:.1f}px;'
                f'width:{rec.w:.1f}px;height:{rec.h:.1f}px;">'
            )
            continue
        d = rec.data
        x, y, w, h = d["x"], d["y"], d["w"], d["h"]
        if d["kind"] == "line":
            thick = rec.line.width.pt * 4 / 3 if rec.line.width is not None else 1
            color = _css_color(rec.line.color) or "#D6DCE5"
            if abs(w) >= abs(h):
                parts.append(
                    f'<div style="position:absolute;left:{x:.1f}px;top:{y - thick / 2:.1f}px;'
                    f'width:{max(abs(w), 0.5):.1f}px;height:{thick:.1f}px;background:{color};"></div>'
                )
            else:
                parts.append(
                    f'<div style="position:absolute;left:{x - thick / 2:.1f}px;top:{y:.1f}px;'
                    f'width:{thick:.1f}px;height:{max(abs(h), 0.5):.1f}px;background:{color};"></div>'
                )
            continue

        fill = _css_color(d["fill_color"]) if d["fill_solid"] else "transparent"
        stroke = _css_color(rec.line.color)
        lw = rec.line.width.pt * 4 / 3 if rec.line.width is not None else 0
        border = f"{lw:.1f}px solid {stroke}" if stroke and lw else "none"
        radius = 0
        if d.get("shape") == MSO_SHAPE.ROUNDED_RECTANGLE:
            radius = float(rec.adjustments[0]) * min(w, h)
        clip = ""
        if d.get("shape") == MSO_SHAPE.ISOSCELES_TRIANGLE:
            clip = "clip-path:polygon(50% 100%,0 0,100% 0);"
        elif d.get("shape") == MSO_SHAPE.RIGHT_ARROW:
            clip = "clip-path:polygon(0 25%,62% 25%,62% 0,100% 50%,62% 100%,62% 75%,0 75%);"
        parts.append(
            f'<div style="position:absolute;left:{x:.1f}px;top:{y:.1f}px;width:{w:.1f}px;'
            f'height:{h:.1f}px;background:{fill};border:{border};'
            f'border-radius:{radius:.1f}px;{clip}"></div>'
        )
        if d["kind"] == "shape":
            html = _render_tf(rec)
            if html:
                parts.append(html)
        else:
            parts.append(_render_tf(rec))
    parts.append("</div>")

    page = f"""<!doctype html><html><head><meta charset="utf-8">
<title>{_esc(title)}</title>
<style>
  html,body{{margin:0;padding:0;background:#8b97a8;}}
  *{{box-sizing:border-box;font-family:"微软雅黑","Microsoft YaHei",sans-serif;}}
  .slide{{position:relative;width:{W}px;height:{H}px;overflow:visible;
         margin:0 auto;outline:1px solid #000;}}
</style></head><body>
{''.join(parts)}
</body></html>"""
    with open(out_html, "w", encoding="utf-8") as f:
        f.write(page)


def main():
    import main as deck

    out_dir = os.path.join(HERE, "preview")
    os.makedirs(out_dir, exist_ok=True)

    # 单位直通：px(v) -> v
    ident = lambda v: v  # noqa: E731
    base.px = ident
    deck.pages_a.px = ident
    deck.pages_b.px = ident
    deck.pages_a.ASSETS = os.path.join(ROOT, "assets")
    deck.pages_b.ASSETS = os.path.join(ROOT, "assets")

    files = []
    for i, build in enumerate(deck.BUILDERS, 1):
        s = MockSlide()
        build(s)
        f = os.path.join(out_dir, f"p{i:02d}.html")
        render(s, f, f"P{i:02d} {build.__name__}")
        files.append(f"p{i:02d}.html")
        print("rendered", f)

    idx = ["<!doctype html><html><head><meta charset='utf-8'><title>答辩 PPT 预览</title>",
           "<style>body{margin:0;background:#333;padding:16px;}"
           "iframe{width:1280px;height:720px;border:0;display:block;margin:0 0 16px 0;"
           "background:#fff;}</style></head><body>"]
    idx += [f"<iframe src='{f}'></iframe>" for f in files]
    idx.append("</body></html>")
    with open(os.path.join(out_dir, "index.html"), "w", encoding="utf-8") as f:
        f.write("\n".join(idx))
    print("index:", os.path.join(out_dir, "index.html"))


if __name__ == "__main__":
    main()
