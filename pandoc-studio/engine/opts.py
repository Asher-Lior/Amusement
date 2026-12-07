"""参数模型：默认值、规范化、纸张尺寸表。

前后端共用同一套字段名，前端提交的 JSON 在这里被清洗成安全的值，
避免任何字段直接拼进命令行时出现意外内容。
"""
from __future__ import annotations

import copy

from . import fonts as fonts_mod

# 纸张尺寸（mm）：宽 x 高（纵向）
PAPERS = {
    "A3": (297.0, 420.0),
    "A4": (210.0, 297.0),
    "A5": (148.0, 210.0),
    "B5": (176.0, 250.0),
    "Letter": (215.9, 279.4),
    "Legal": (215.9, 355.6),
    "16K": (184.0, 260.0),
    "custom": (210.0, 297.0),
}

DEFAULTS = {
    "target": "docx",
    "meta": {
        "title": "",
        "subtitle": "",
        "date": "",
        "abstract": "",
        "keywords": "",
        "lang": "zh-CN",
    },
    # 分栏只对 PDF / DOCX 生效。arXiv 预设：A4、正文两栏、标题/摘要跨栏。
    "layout": {
        "columns": 1,
        "preset": "arxiv",
    },
    "page": {
        "paper": "A4",
        "width": 210,
        "height": 297,
        "orient": "portrait",
        "m_top": 25,
        "m_bottom": 25,
        "m_left": 25,
        "m_right": 25,
        "page_numbers": True,
    },
    "body": {
        "font_latin": "Times New Roman",
        "font_cjk": "宋体",
        "size": 12,
        "line": 1.5,
        # 学术论文观感：正文左对齐。Word 没有 TeX 的断字算法，两端对齐
        # 在双栏/窄栏里会把词间距拉大约 3 倍，看起来像“字距过大”。
        "align": "left",
        "indent": 2,
        "before": 0,
        "after": 6,
    },
    # 学术论文默认：正文宋体小四、标题黑体、全篇黑色（学术排版不用彩色标题）
    "headings": {
        "h1": {"size": 16, "bold": True, "italic": False, "color": "000000", "align": "center", "before": 18, "after": 10, "font_cjk": "黑体", "font_latin": ""},
        "h2": {"size": 14, "bold": True, "italic": False, "color": "000000", "align": "left", "before": 14, "after": 8, "font_cjk": "黑体", "font_latin": ""},
        "h3": {"size": 12, "bold": True, "italic": False, "color": "000000", "align": "left", "before": 12, "after": 6, "font_cjk": "黑体", "font_latin": ""},
        "h4": {"size": 12, "bold": True, "italic": False, "color": "000000", "align": "left", "before": 10, "after": 4, "font_cjk": "黑体", "font_latin": ""},
        "h5": {"size": 12, "bold": True, "italic": False, "color": "000000", "align": "left", "before": 8, "after": 4, "font_cjk": "黑体", "font_latin": ""},
        "h6": {"size": 11, "bold": True, "italic": False, "color": "000000", "align": "left", "before": 8, "after": 4, "font_cjk": "黑体", "font_latin": ""},
    },
    "title_block": {"size": 18, "bold": True, "italic": False, "color": "000000", "align": "center", "font_cjk": "黑体", "font_latin": ""},
    "toc": {"on": False, "depth": 3, "title": "目录"},
    "number_sections": False,
    "code": {"font": "Consolas", "size": 10, "theme": "tango", "numbers": False, "bg": True},
    "table": {
        "style": "three_line",
        "width": 100,
        "align": "center",
        "head_bold": True,
        "head_bg": False,
        "head_color": "F2F2F2",
        "zebra": False,
        "font_scale": 0.95,
        "cell_pad": 5,
    },
    "slide": {"level": 2},
    "image": {
        "auto": True,
        "max_width": 100,
        "align": "center",
    },
    "extra": {
        "pdf_engine": "web",
        "highlight": True,
        "shift_heading": 0,
        "wrap": "preserve",
        "css_theme": "clean",
        # 自动移除标题后的作者/单位/页脚信息块（PDF 转换最常见的脏数据）
        "strip_author": True,
    },
}

# 允许的颜色值只接受 6 位十六进制，防止把任意文本注入 XML/CSS
VALID_ALIGN = {"left", "center", "right", "both", "justify"}
VALID_TARGETS = {"docx", "pdf", "latex", "html", "epub", "pptx", "odt", "rtf", "markdown"}

# 双栏间距（mm）。LaTeX 与 Word 使用同一个值，保证两边观感接近。
COLUMN_GAP_MM = 7.0
COLUMN_TARGETS = {"docx", "pdf"}


def effective_columns(o: dict) -> int:
    """只有 PDF / DOCX 真正分栏；其他输出格式忽略该设置。"""
    if not isinstance(o, dict) or o.get("target") not in COLUMN_TARGETS:
        return 1
    try:
        return 2 if int((o.get("layout") or {}).get("columns", 1)) == 2 else 1
    except (TypeError, ValueError):
        return 1


def column_width_mm(o: dict) -> float:
    """当前分栏模式下每一栏的可用正文宽度。"""
    p = o.get("page") or {}
    width = float(p.get("w_mm") or p.get("width") or 210)
    avail = width - float(p.get("m_left", 25)) - float(p.get("m_right", 25))
    cols = effective_columns(o)
    if cols > 1:
        avail = (avail - COLUMN_GAP_MM * (cols - 1)) / cols
    return max(20.0, avail)
HIGHLIGHT_THEMES = [
    "pygments", "tango", "espresso", "zenburn", "kate", "monochrome", "breezedark",
    "haddock", "atom-one", "gruvbox", "nord", "solarized-dark", "solarized-light",
]


def _num(value, default, lo=None, hi=None):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default
    if v != v:  # NaN
        return default
    if lo is not None:
        v = max(lo, v)
    if hi is not None:
        v = min(hi, v)
    return v


def _int(value, default, lo=None, hi=None):
    return int(round(_num(value, default, lo, hi)))


def _color(value, default):
    v = str(value or "").strip().lstrip("#").upper()
    if len(v) == 3:
        v = "".join(c * 2 for c in v)
    if len(v) == 6 and all(c in "0123456789ABCDEF" for c in v):
        return v
    return default


def _align(value, default):
    v = str(value or "").lower()
    if v in VALID_ALIGN:
        return "both" if v == "justify" else v
    return default


def _text(value, default="", limit=300):
    v = str(value if value is not None else default)
    return v[:limit]


def normalize(raw: dict | None, target: str | None = None) -> dict:
    """把任意请求体合并到默认值上，并做类型/范围约束。"""
    raw = raw if isinstance(raw, dict) else {}
    out = copy.deepcopy(DEFAULTS)
    t = str(raw.get("target") or target or "docx").lower()
    out["target"] = t if t in VALID_TARGETS else "docx"

    # meta
    m = raw.get("meta") or {}
    for k in ("title", "subtitle", "date", "keywords", "lang"):
        out["meta"][k] = _text(m.get(k, out["meta"][k]), limit=200)
    # 摘要单独放宽长度，保留换行；Word / PDF 都按跨栏前置内容处理。
    out["meta"]["abstract"] = str(m.get("abstract", out["meta"]["abstract"]) or "")[:20000]
    if not out["meta"]["lang"]:
        out["meta"]["lang"] = "zh-CN"

    # 分栏：目前只支持单栏 / 通用 arXiv 双栏
    lay = raw.get("layout") or {}
    out["layout"] = {
        "columns": _int(lay.get("columns"), 1, 1, 2),
        "preset": "arxiv",
    }

    # page
    p = raw.get("page") or {}
    paper = str(p.get("paper") or "A4")
    out["page"]["paper"] = paper if paper in PAPERS else "A4"
    w = _num(p.get("width"), PAPERS[out["page"]["paper"]][0], 40, 2000)
    h = _num(p.get("height"), PAPERS[out["page"]["paper"]][1], 40, 2000)
    if out["page"]["paper"] != "custom":
        w, h = PAPERS[out["page"]["paper"]]
    out["page"]["width"] = round(w, 1)
    out["page"]["height"] = round(h, 1)
    out["page"]["orient"] = "landscape" if str(p.get("orient")) == "landscape" else "portrait"
    for k in ("m_top", "m_bottom", "m_left", "m_right"):
        out["page"][k] = round(_num(p.get(k), out["page"][k], 0, 120), 1)
    out["page"]["page_numbers"] = bool(p.get("page_numbers", True))

    # body
    b = raw.get("body") or {}
    out["body"]["font_latin"] = _text(b.get("font_latin"), out["body"]["font_latin"], 60) or "Times New Roman"
    out["body"]["font_cjk"] = _text(b.get("font_cjk"), out["body"]["font_cjk"], 60) or "宋体"
    out["body"]["size"] = round(_num(b.get("size"), 12, 6, 48), 1)
    out["body"]["line"] = round(_num(b.get("line"), 1.5, 0.8, 4), 2)
    out["body"]["align"] = _align(b.get("align"), "left")
    out["body"]["indent"] = round(_num(b.get("indent"), 2, 0, 8), 1)
    out["body"]["before"] = round(_num(b.get("before"), 0, 0, 120), 1)
    out["body"]["after"] = round(_num(b.get("after"), 6, 0, 120), 1)

    # headings
    hd = raw.get("headings") or {}
    for lvl in ("h1", "h2", "h3", "h4", "h5", "h6"):
        src = hd.get(lvl) or {}
        d = out["headings"][lvl]
        out["headings"][lvl] = {
            "size": round(_num(src.get("size"), d["size"], 6, 96), 1),
            "bold": bool(src.get("bold", d["bold"])),
            "italic": bool(src.get("italic", d["italic"])),
            "color": _color(src.get("color"), d["color"]),
            "align": _align(src.get("align"), d["align"]),
            "before": round(_num(src.get("before"), d["before"], 0, 200), 1),
            "after": round(_num(src.get("after"), d["after"], 0, 200), 1),
            "font_cjk": _text(src.get("font_cjk", d["font_cjk"]), d["font_cjk"], 60),
            "font_latin": _text(src.get("font_latin", d["font_latin"]), d["font_latin"], 60),
        }

    # title block
    tb = raw.get("title_block") or {}
    d = out["title_block"]
    out["title_block"] = {
        "size": round(_num(tb.get("size"), d["size"], 6, 96), 1),
        "bold": bool(tb.get("bold", d["bold"])),
        "italic": bool(tb.get("italic", d["italic"])),
        "color": _color(tb.get("color"), d["color"]),
        "align": _align(tb.get("align"), d["align"]),
        "font_cjk": _text(tb.get("font_cjk", d["font_cjk"]), d["font_cjk"], 60),
        "font_latin": _text(tb.get("font_latin", d["font_latin"]), d["font_latin"], 60),
    }

    # toc
    tc = raw.get("toc") or {}
    out["toc"] = {
        "on": bool(tc.get("on", False)),
        "depth": _int(tc.get("depth"), 3, 1, 6),
        "title": _text(tc.get("title"), "目录", 40) or "目录",
    }
    out["number_sections"] = bool(raw.get("number_sections", False))

    # code
    c = raw.get("code") or {}
    out["code"] = {
        "font": _text(c.get("font"), "Consolas", 60) or "Consolas",
        "size": round(_num(c.get("size"), 10, 5, 30), 1),
        "theme": str(c.get("theme") or "tango"),
        "numbers": bool(c.get("numbers", False)),
        "bg": bool(c.get("bg", True)),
    }
    if out["code"]["theme"] not in HIGHLIGHT_THEMES:
        out["code"]["theme"] = "tango"

    # table
    tb2 = raw.get("table") or {}
    style = str(tb2.get("style") or "three_line")
    out["table"] = {
        "style": style if style in ("three_line", "grid", "rows", "none") else "three_line",
        "width": round(_num(tb2.get("width"), 100, 20, 100), 0),
        "align": _align(tb2.get("align"), "center"),
        "head_bold": bool(tb2.get("head_bold", True)),
        "head_bg": bool(tb2.get("head_bg", False)),
        "head_color": _color(tb2.get("head_color"), "F2F2F2"),
        "zebra": bool(tb2.get("zebra", False)),
        "font_scale": round(_num(tb2.get("font_scale"), 0.95, 0.6, 1.2), 2),
        "cell_pad": round(_num(tb2.get("cell_pad"), 5, 0, 30), 1),
    }

    # slide（pptx 专用）
    sl = raw.get("slide") or {}
    out["slide"] = {"level": _int(sl.get("level"), 2, 1, 6)}

    # image（图片自适应；对齐固定居中，不再接受 left/right）
    im = raw.get("image") or {}
    out["image"] = {
        "auto": bool(im.get("auto", True)),
        "max_width": round(_num(im.get("max_width"), 100, 20, 100), 0),
        "align": "center",
    }

    # extra
    e = raw.get("extra") or {}
    engine = str(e.get("pdf_engine") or "web").lower()
    out["extra"] = {
        "pdf_engine": engine if engine in ("web", "xelatex", "pdflatex", "lualatex") else "web",
        "highlight": bool(e.get("highlight", True)),
        "shift_heading": _int(e.get("shift_heading"), 0, 0, 3),
        "wrap": "preserve",
        "css_theme": str(e.get("css_theme") or "clean"),
        "strip_author": bool(e.get("strip_author", True)),
    }

    # 横向时交换宽高（用于 docx / pdf 的页面尺寸）
    if out["page"]["orient"] == "landscape":
        out["page"]["w_mm"], out["page"]["h_mm"] = out["page"]["height"], out["page"]["width"]
    else:
        out["page"]["w_mm"], out["page"]["h_mm"] = out["page"]["width"], out["page"]["height"]

    # 字体兜底：配置里残留的本机不存在的字体名，统一映射到可用字体
    fonts_mod.resolve_options(out)

    return out
