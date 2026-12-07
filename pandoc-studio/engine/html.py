"""HTML 输出 / 实时预览共用：把参数编译成一份自包含 CSS。

预览与实际导出使用同一份 CSS，所见即所得。
"""
from __future__ import annotations

from .opts import COLUMN_GAP_MM, effective_columns

HIGHLIGHT_CSS = {
    "tango": """
pre > code.sourceCode { white-space: pre; position: relative; }
div.sourceCode { margin: 1em 0; }
pre.sourceCode { margin: 0; }
code.sourceCode > span { display: inline-block; line-height: 1.35; }
pre.numberSource code { counter-reset: source-line 0; }
pre.numberSource code > span { position: relative; left: -4em; counter-increment: source-line; }
pre.numberSource code > span > a:first-child::before { content: counter(source-line);
  position: relative; left: -1em; text-align: right; vertical-align: baseline;
  border: none; display: inline-block; width: 3em; color: #aaaaaa; }
pre.numberSource { margin-left: 3em; border-left: 1px solid #aaaaaa; padding-left: 4px; }
@media screen { div.sourceCode { overflow: auto; } }
code span.kw { color: #204a87; font-weight: bold; }
code span.dt { color: #204a87; }
code span.dv { color: #0000cf; }
code span.bn { color: #0000cf; }
code span.fl { color: #0000cf; }
code span.ch { color: #4e9a06; }
code span.st { color: #4e9a06; }
code span.vs { color: #4e9a06; }
code span.ss { color: #4e9a06; }
code span.co { color: #8f5902; font-style: italic; }
code span.ot { color: #8f5902; }
code span.al { color: #ef2929; font-weight: bold; }
code span.fu { color: #000000; }
code span.er { color: #a40000; font-weight: bold; }
code span.wa { color: #8f5902; font-style: italic; }
code span.cn { color: #8f5902; }
code span.sc { color: #0000cf; }
code span.dt { color: #204a87; }
code span.kw { color: #204a87; }
code span.cf { color: #204a87; font-weight: bold; }
code span.im { color: #000000; }
code span.bu { color: #204a87; }
code span.ex { color: #204a87; }
code span.pp { color: #8f5902; }
code span.at { color: #8f5902; }
code span.do { color: #8f5902; }
code span.an { color: #8f5902; font-style: italic; }
code span.cv { color: #8f5902; font-style: italic; }
code span.op { color: #ce5c00; }
""",
    "breezedark": """
pre > code.sourceCode { white-space: pre; position: relative; }
code.sourceCode > span { display: inline-block; line-height: 1.35; }
pre.sourceCode { margin: 0; }
@media screen { div.sourceCode { overflow: auto; } }
code span.kw { color: #c678dd; font-weight: bold; }
code span.dt { color: #e5c07b; }
code span.dv { color: #d19a66; }
code span.bn { color: #d19a66; }
code span.fl { color: #d19a66; }
code span.ch { color: #98c379; }
code span.st { color: #98c379; }
code span.vs { color: #98c379; }
code span.ss { color: #56b6c2; }
code span.co { color: #7f848e; font-style: italic; }
code span.ot { color: #61afef; }
code span.al { color: #e06c75; font-weight: bold; }
code span.fu { color: #61afef; }
code span.er { color: #e06c75; font-weight: bold; }
code span.wa { color: #e5c07b; font-style: italic; }
code span.cn { color: #d19a66; }
code span.sc { color: #56b6c2; }
code span.cf { color: #c678dd; font-weight: bold; }
code span.im { color: #c678dd; }
code span.bu { color: #e5c07b; }
code span.ex { color: #56b6c2; }
code span.pp { color: #d19a66; }
code span.at { color: #d19a66; }
code span.do { color: #7f848e; font-style: italic; }
code span.an { color: #7f848e; font-style: italic; }
code span.cv { color: #7f848e; font-style: italic; }
code span.op { color: #56b6c2; }
""",
    "monochrome": """
pre > code.sourceCode { white-space: pre; position: relative; }
code.sourceCode > span { display: inline-block; line-height: 1.35; }
@media screen { div.sourceCode { overflow: auto; } }
code span.kw, code span.cf { font-weight: bold; }
code span.co, code span.an { font-style: italic; color: #666; }
code span.st, code span.ch, code span.vs, code span.ss { color: #444; }
""",
}


FONT_ALIAS = {
    "宋体": ["SimSun", "Songti SC"],
    "黑体": ["SimHei", "Heiti SC"],
    "楷体": ["KaiTi", "STKaiti", "Kaiti SC"],
    "仿宋": ["FangSong", "STFangsong"],
    "微软雅黑": ["Microsoft YaHei"],
    "等线": ["DengXian"],
    "思源宋体": ["Noto Serif SC", "NotoSerifSC"],
    "思源黑体": ["Noto Sans SC", "NotoSansSC"],
    "华文宋体": ["STSong"],
    "华文楷体": ["STKaiti"],
    "方正书宋": ["FZShuSong"],
}


def _font_names(name: str) -> list[str]:
    """中文族名在 Chromium 上不一定被识别，补上英文别名。

    空名字必须返回空列表：标题字体选择「跟随正文」时字段就是空串，
    若不特判会生成 font-family: "" 这种无效声明，标题将偏离正文字体。
    """
    name = str(name or "").strip()
    if not name:
        return []
    names = [name]
    for alias in FONT_ALIAS.get(name, []):
        if alias not in names:
            names.append(alias)
    return names


_GENERIC_FAMILIES = {"serif", "sans-serif", "monospace", "system-ui", "cursive"}


def _stack(names: list[str]) -> str:
    """拼 CSS font-family：去空、去重（不区分大小写），通用族名不加引号。"""
    out: list[str] = []
    seen: set[str] = set()

    def push(name: str) -> None:
        raw = str(name or "").strip()
        if not raw:
            return
        unquoted = raw.strip('"').strip("'")
        key = unquoted.lower()
        if key in seen:
            return
        seen.add(key)
        out.append(unquoted if key in _GENERIC_FAMILIES else '"%s"' % unquoted)

    for n in names:
        push(n)
    push("PingFang SC")
    push("Microsoft YaHei")
    push("serif")
    return ", ".join(out)


def _css_font_stack(o: dict) -> str:
    return _stack([o["body"]["font_latin"]] + _font_names(o["body"]["font_cjk"]))


def _heading_font(h: dict, o: dict) -> str:
    """标题字体：任一侧留空即跟随正文对应的一侧（与 DOCX/LaTeX 行为一致）。"""
    latin = h.get("font_latin") or o["body"]["font_latin"]
    cjk = h.get("font_cjk") or o["body"]["font_cjk"]
    return _stack([latin] + _font_names(cjk))


def build_css(o: dict) -> str:
    b, pg, t = o["body"], o["page"], o["table"]
    lines: list[str] = []

    lines.append(":root { --ink:#1a1a1a; }")
    lines.append("* { box-sizing: border-box; }")
    lines.append("@page { size: %smm %smm; margin: %smm %smm %smm %smm; }"
                 % (pg["w_mm"], pg["h_mm"], pg["m_top"], pg["m_right"], pg["m_bottom"], pg["m_left"]))
    lines.append("html, body { margin:0; padding:0; background:#fff; }")
    lines.append(
        'body { font-family: %s; font-size: %spt; line-height: %s; color: var(--ink); '
        'text-align: %s; -webkit-font-smoothing: antialiased; }\n'
        % (_css_font_stack(o), b["size"], b["line"],
           {"both": "justify", "justify": "justify", "left": "left",
            "center": "center", "right": "right"}[b["align"]])
    )
    lines.append(".page { width: %smm; min-height: %smm; padding: %smm %smm %smm %smm; "
                 "margin: 0 auto; background: #fff; }" % (
                     pg["w_mm"], pg["h_mm"], pg["m_top"], pg["m_right"], pg["m_bottom"], pg["m_left"]))

    # 正文段落
    lines.append("p { margin: 0 0 %spt; text-indent: %sem; orphans: 3; widows: 3; }" % (b["after"], b["indent"]))
    lines.append("li p, td p, th p, blockquote p, figcaption p, .footnote p, #TOC p "
                 "{ text-indent: 0; margin-bottom: 2pt; }")

    # 标题
    for i in range(1, 7):
        h = o["headings"]["h%d" % i]
        weight = "700" if h["bold"] else "400"
        style = "italic" if h["italic"] else "normal"
        lines.append(
            "h%d { font-family: %s; font-size: %spt; color: #%s; font-weight: %s; "
            "font-style: %s; text-align: %s; margin: %spt 0 %spt; line-height: 1.25; "
            "text-indent: 0; page-break-after: avoid; break-after: avoid; }"
            % (i, _heading_font(h, o), h["size"], h["color"], weight, style,
               {"both": "left", "justify": "left", "left": "left",
                "center": "center", "right": "right"}[h["align"]],
               h["before"], h["after"])
        )
    lines.append("h1 { border: none; }")

    # 标题页
    tb = o["title_block"]
    lines.append("#title-block-header { text-align: %s; margin: 0 0 24pt; padding: 0; }"
                 % {"both": "center", "justify": "center", "left": "left",
                    "center": "center", "right": "right"}[tb["align"]])
    lines.append("#title-block-header .title { font-family: %s; font-size: %spt; "
                 "color: #%s; font-weight: %s; font-style: %s; line-height: 1.25; "
                 "margin: 0 0 6pt; }"
                 % (_heading_font(tb, o), tb["size"], tb["color"],
                    "700" if tb["bold"] else "400",
                    "italic" if tb["italic"] else "normal"))
    lines.append("#title-block-header .subtitle { font-size: %spt; color: #595959; "
                 "font-style: italic; margin: 0 0 10pt; }" % max(10, tb["size"] * 0.6))
    lines.append("#title-block-header .date "
                 "{ font-size: %spt; color: #333; margin: 0 0 4pt; }" % b["size"])
    lines.append("#title-block-header .abstract { text-align: justify; margin: 14pt 0 0; "
                 "font-size: %spt; line-height: %s; }" % (max(8, b["size"] - 1), b["line"]))
    lines.append("#title-block-header .abstract-title { font-weight: 700; "
                 "text-align: center; margin: 0 0 5pt; font-size: %spt; }" % b["size"])
    lines.append("#title-block-header .abstract p { text-indent: 0; margin: 0 0 4pt; }")

    # 目录
    lines.append("#TOC { margin: 0 0 20pt; page-break-after: always; }")
    lines.append("#TOC ul { list-style: none; padding-left: 0; margin: 0; }")
    lines.append("#TOC ul ul { padding-left: 16pt; }")
    lines.append("#TOC li { margin: 3pt 0; text-indent: 0; font-size: %spt; }" % b["size"])
    lines.append("#TOC > ul > li { font-weight: 600; margin-top: 6pt; }")
    lines.append("#TOC a { color: inherit; text-decoration: none; }")

    # 列表
    lines.append("ul, ol { margin: 6pt 0 8pt; padding-left: 26pt; }")
    lines.append("li { margin: 2pt 0; }")
    lines.append("li > ul, li > ol { margin: 2pt 0; }")
    lines.append("dt { font-weight: 700; margin-top: 6pt; }")
    lines.append("dd { margin: 0 0 4pt 26pt; }")

    # 引用
    lines.append("blockquote { margin: 8pt 0; padding: 0 0 0 12pt; border-left: 3px solid #d0d7de; "
                 "color: #444; }")

    # 代码
    c = o["code"]
    if c["bg"]:
        lines.append("div.sourceCode, pre:not(.sourceCode) { background: #f6f8fa; "
                     "border: 1px solid #e1e4e8; border-radius: 4pt; padding: 8pt 10pt; "
                     "margin: 8pt 0; page-break-inside: avoid; }")
        lines.append("blockquote div.sourceCode { background: #f2f4f7; }")
    else:
        lines.append("div.sourceCode, pre:not(.sourceCode) { margin: 8pt 0; padding: 0; }")
    lines.append("pre, code { font-family: \"%s\", \"Courier New\", monospace; }" % c["font"])
    lines.append("pre { font-size: %spt; line-height: 1.4; overflow-x: auto; white-space: pre-wrap; "
                 "word-break: break-word; text-align: left; }" % c["size"])
    lines.append("pre code { background: none; padding: 0; border: none; font-size: inherit; }")
    lines.append("p code, li code, td code, h1 code, h2 code, h3 code, h4 code "
                 "{ background: #f0f2f4; padding: 0 3pt; border-radius: 3pt; "
                 "font-size: 0.9em; text-indent: 0; }")
    lines.append("a { color: #333333; text-decoration: none; }")
    lines.append(HIGHLIGHT_CSS.get(c["theme"], HIGHLIGHT_CSS["tango"]))

    # 表格
    tstyle = t.get("style", "three_line")
    tsize = round(float(b["size"]) * float(t.get("font_scale", 0.95)), 1)
    pad = float(t.get("cell_pad", 5))
    cell_pad = "%spt %spt" % (pad, max(4, pad * 1.6))
    lines.append("table { border-collapse: collapse; margin: 10pt auto; width: %s%%; "
                 "font-size: %spt; page-break-inside: avoid; }" % (t["width"], tsize))
    if tstyle == "three_line":
        lines.append("table { border-top: 1.4pt solid #1a1a1a; border-bottom: 1.4pt solid #1a1a1a; }")
        lines.append("thead th { border-bottom: 0.7pt solid #1a1a1a; }")
        lines.append("th, td { border-left: none; border-right: none; }")
    elif tstyle == "grid":
        lines.append("table { border: 0.7pt solid #A6A6A6; }")
        lines.append("th, td { border: 0.7pt solid #A6A6A6; }")
    elif tstyle == "rows":
        lines.append("table { border-top: 1.4pt solid #1a1a1a; border-bottom: 1.4pt solid #1a1a1a; }")
        lines.append("tbody tr { border-bottom: 0.5pt solid #D9D9D9; }")
        lines.append("tbody tr:last-child { border-bottom: none; }")
        lines.append("th, td { border-left: none; border-right: none; }")
    else:
        lines.append("th, td { border: none; }")

    lines.append("th, td { padding: %s; text-indent: 0; vertical-align: top; }" % cell_pad)
    lines.append("thead th { font-weight: %s; }" % ("700" if t.get("head_bold", True) else "400"))
    if t["head_bg"]:
        lines.append("thead th { background: #%s; }" % t["head_color"])
    if t.get("zebra"):
        lines.append("tbody tr:nth-child(even) { background: #F7F9FB; }")
    lines.append("caption { caption-side: top; font-size: 0.9em; color: #444; margin-bottom: 4pt; }")
    lines.append("table code { font-size: 0.95em; }")

    # 图片：宽度自适应由 imagefit 在 markdown 层注入；对齐固定居中
    lines.append("img { max-width: 100%; height: auto; }")
    lines.append("p > img { display: block; margin-left: auto; margin-right: auto; }")
    lines.append("figure { margin: 10pt 0; text-align: center; }")
    lines.append("figure p { margin: 0; text-align: center; }")
    lines.append("figure img { display: block; margin-left: auto; margin-right: auto; }")
    lines.append("figcaption { font-size: 0.9em; color: #555; margin-top: 4pt; text-align: center; }")
    lines.append("hr { border: none; border-top: 1px solid #d0d7de; margin: 14pt 0; }")

    # 双栏预览：标题/摘要已在 .paper-columns 外，因此天然跨栏
    if effective_columns(o) == 2:
        lines.append(".paper-columns { column-count: 2; column-gap: %smm; "
                     "column-fill: auto; }" % COLUMN_GAP_MM)
        lines.append(".paper-columns h1, .paper-columns h2, .paper-columns h3, "
                     ".paper-columns h4 { break-after: avoid; page-break-after: avoid; }")
        lines.append(".paper-columns figure, .paper-columns table, "
                     ".paper-columns pre, .paper-columns blockquote { break-inside: avoid; "
                     "page-break-inside: avoid; }")

    # 打印时交给 @page 控制边距，避免与纸张容器叠加
    lines.append("@media print { html, body { margin: 0; background: #fff; } "
                 ".page { width: auto; min-height: 0; padding: 0; margin: 0; } }")

    # 脚注
    lines.append(".footnotes { font-size: 0.9em; color: #444; border-top: 1px solid #ddd; "
                 "margin-top: 20pt; padding-top: 8pt; }")

    return "\n".join(lines)


def wrap_html(o: dict, body_html: str) -> str:
    """把 pandoc 输出的片段包成一页完整 HTML（file:// 打开即可查看）。"""
    title = o["meta"]["title"] or "文档"
    return (
        '<!DOCTYPE html>\n<html lang="%s">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        "<title>%s</title>\n<style>\n%s\n</style>\n</head>\n"
        '<body>\n<div class="page">\n%s\n</div>\n</body>\n</html>\n'
        % (o["meta"]["lang"], title.replace("<", "&lt;"), build_css(o), body_html)
    )
