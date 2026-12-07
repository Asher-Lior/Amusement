"""PDF / LaTeX 输出：生成 LaTeX 导言区，控制字体、字号、行距、标题格式。

PDF 走 xelatex + ctexart（中文字体开箱可用），标题细节用 titlesec 精确控制。
"""
from __future__ import annotations

import os
import re

from . import paths
from .opts import COLUMN_GAP_MM, effective_columns, normalize

# LaTeX 只有 5 级标题命令，第 6 级沿用 subparagraph 的格式
LEVELS = [
    ("section", "h1"),
    ("subsection", "h2"),
    ("subsubsection", "h3"),
    ("paragraph", "h4"),
    ("subparagraph", "h5"),
]

ALIGN_CMD = {
    "left": "\\raggedright",
    "center": "\\centering",
    "right": "\\raggedleft",
    "both": "",
}


def _tex_escape(s: str) -> str:
    return (str(s).replace("\\", "\\textbackslash{}").replace("&", "\\&")
            .replace("%", "\\%").replace("#", "\\#").replace("_", "\\_")
            .replace("{", "\\{").replace("}", "\\}"))


def two_column(o: dict) -> bool:
    """分栏只用于 PDF；Word 走 docx 的分节逻辑。"""
    return o.get("target") == "pdf" and effective_columns(o) == 2


def write_header(o: dict, path: str) -> str:
    b, pg = o["body"], o["page"]
    lines: list[str] = []

    # --- 双栏 arXiv 版式 ---
    if two_column(o):
        # 摘要跨栏用模板里的 \twocolumn[...]，不用 cuted 的 strip：
        # strip 与 table* 跨栏浮动体冲突，会让摘要整段丢失。
        lines.append("\\usepackage{balance}")  # 最后一页两栏高度平衡
        lines.append("\\usepackage{adjustbox}")  # 宽表单栏时按栏宽等比缩放
        lines.append("\\setlength{\\columnsep}{%smm}" % COLUMN_GAP_MM)
        lines.append("\\setlength{\\columnseprule}{0pt}")

    # --- 字体 ---
    lines.append("\\usepackage{xeCJK}")
    lines.append("\\usepackage{fontspec}")
    lines.append("\\IfFontExistsTF{%s}{\\setCJKmainfont{%s}[BoldFont=SimHei]}{}"
                 % (_tex_escape(b["font_cjk"]), _tex_escape(b["font_cjk"])))
    lines.append("\\IfFontExistsTF{%s}{\\setmainfont{%s}}{}"
                 % (_tex_escape(b["font_latin"]), _tex_escape(b["font_latin"])))
    lines.append("\\XeTeXlinebreaklocale \"zh\"")
    lines.append("\\XeTeXlinebreakskip = 0pt plus 1pt")

    # --- 行距 / 缩进 / 对齐 ---
    lines.append("\\linespread{%s}\\selectfont" % float(b["line"]))
    # ctexart 只提供 10/11/12pt 三档，这里强制成用户设定的正文字号
    lines.append("\\AtBeginDocument{\\fontsize{%s}{%s}\\selectfont}"
                 % (float(b["size"]), round(float(b["size"]) * 1.22, 1)))
    lines.append("\\usepackage{indentfirst}")
    lines.append("\\setlength{\\parindent}{%sem}" % float(b["indent"]))
    lines.append("\\setlength{\\parskip}{%spt}" % float(b["after"]))
    if b["align"] == "left":
        lines.append("\\raggedright")

    # --- 标题 ---
    lines.append("\\usepackage{titlesec}")
    lines.append("\\usepackage{xcolor}")
    # 控制序列名只能含字母，\H1lat 会被解析成 \H + "1lat"，必须用字母
    tag = {i: chr(ord("A") + i - 1) for i in range(1, 10)}
    for i, (cmd, key) in enumerate(LEVELS, start=1):
        h = o["headings"][key]
        lines.append("\\definecolor{H%dcol}{HTML}{%s}" % (i, h["color"]))
        style = "\\normalfont\\fontsize{%s}{%s}\\selectfont" % (
            float(h["size"]), round(float(h["size"]) * 1.22, 1))
        # 标题可独立指定字体（留空则跟随正文）
        # 用 IfFontExistsTF 包一层：字体不存在时安全跳过，避免 font "xxx" cannot be found
        if h.get("font_latin"):
            t = tag[i]
            name = _tex_escape(h["font_latin"])
            lines.append("\\newif\\ifH%slat" % t)
            lines.append("\\IfFontExistsTF{%s}{\\newfontfamily\\H%slat{%s}\\H%slattrue}{}"
                         % (name, t, name, t))
            style += "\\ifH%slat\\H%slat\\fi" % (t, t)
        if h.get("font_cjk"):
            t = tag[i]
            name = _tex_escape(h["font_cjk"])
            lines.append("\\newif\\ifH%scjk" % t)
            lines.append("\\IfFontExistsTF{%s}{\\setCJKfamilyfont{H%scjk}{%s}\\H%scjktrue}{}"
                         % (name, t, name, t))
            style += "\\ifH%scjk\\CJKfamily{H%scjk}\\fi" % (t, t)
        if h["bold"]:
            style += "\\bfseries"
        if h["italic"]:
            style += "\\itshape"
        style += "\\color{H%dcol}" % i
        tail = {"left": "\\raggedright", "center": "\\centering",
                "right": "\\raggedleft", "both": ""}[h["align"]]
        lines.append("\\titleformat{\\%s}[block]{%s%s}{\\the%s}{0.6em}{}"
                     % (cmd, style, tail, cmd))
        lines.append("\\titlespacing*{\\%s}{0pt}{%spt}{%spt}"
                     % (cmd, float(h["before"]), float(h["after"])))

    # --- 表格 ---
    lines.append("\\usepackage{booktabs}")
    lines.append("\\renewcommand{\\arraystretch}{1.25}")

    # --- 图片居中 ---
    # 有题注的图片由 pandoc 模板的 figure 环境 \centering 居中；不再重定义
    # \includegraphics —— Pandoc 3.13 会输出 alt={...} 选项，包装宏里的 ##1/##2
    # 会触发 Illegal parameter number，导致单栏 XeLaTeX 转换直接失败。

    # --- 代码块 ---
    lines.append("\\usepackage{fancyvrb}")
    lines.append("\\fvset{fontsize=\\fontsize{%s}{%s}\\selectfont}"
                 % (float(o["code"]["size"]), round(float(o["code"]["size"]) * 1.35, 1)))
    if o["code"]["numbers"]:
        lines.append("\\fvset{numbers=left,numbersep=6pt}")

    # --- 文题字体 / 字号 / 颜色 ---
    # pandoc 的 \maketitle 固定用 \LARGE，忽略 title_block 配置；这里用 etoolbox
    # 安全替换（模式不匹配时静默跳过，不会让编译失败）。
    tb = o["title_block"]
    lines.append("\\usepackage{etoolbox}")
    lines.append("\\definecolor{Htitlecol}{HTML}{%s}" % tb["color"])
    tf = "\\fontsize{%s}{%s}\\selectfont" % (
        float(tb["size"]), round(float(tb["size"]) * 1.25, 1))
    if tb.get("font_latin"):
        name = _tex_escape(tb["font_latin"])
        lines.append("\\newif\\ifHTlat")
        lines.append("\\IfFontExistsTF{%s}{\\newfontfamily\\HTlat{%s}\\HTlattrue}{}"
                     % (name, name))
        tf += "\\ifHTlat\\HTlat\\fi"
    if tb.get("font_cjk"):
        name = _tex_escape(tb["font_cjk"])
        lines.append("\\newif\\ifHTcjk")
        lines.append("\\IfFontExistsTF{%s}{\\setCJKfamilyfont{HTcjk}{%s}\\HTcjktrue}{}"
                     % (name, name))
        tf += "\\ifHTcjk\\CJKfamily{HTcjk}\\fi"
    if tb["bold"]:
        tf += "\\bfseries"
    if tb["italic"]:
        tf += "\\itshape"
    tf += "\\color{Htitlecol}"
    lines.append("\\newcommand{\\PSTitleFont}{%s}" % tf)
    lines.append("\\makeatletter")
    lines.append("\\patchcmd{\\@maketitle}{\\LARGE \\@title}"
                 "{\\PSTitleFont \\@title}{}{}")
    lines.append("\\makeatother")

    # --- 超链接颜色（延迟到 hyperref 加载后设置）---
    lines.append("\\definecolor{pslink}{HTML}{000000}")
    lines.append("\\definecolor{psurl}{HTML}{333333}")
    lines.append("\\AtBeginDocument{\\hypersetup{linkcolor=pslink,urlcolor=psurl,citecolor=pslink}}")

    # --- 页眉页脚 ---
    lines.append("\\usepackage{fancyhdr}")
    lines.append("\\pagestyle{%s}" % ("plain" if pg["page_numbers"] else "empty"))
    if pg["page_numbers"]:
        lines.append("\\fancyhf{}")
        lines.append("\\fancyfoot[C]{\\small\\thepage}")
        lines.append("\\renewcommand{\\headrulewidth}{0pt}")

    text = "%% 由 Pandoc Studio 自动生成的排版导言区\n" + "\n".join(lines) + "\n"
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def pandoc_args(o: dict, header_path: str) -> list[str]:
    b, pg = o["body"], o["page"]
    args: list[str] = ["-H", header_path]

    args += [
        "--variable", "documentclass=ctexart",
        "--variable", "fontsize=%dpt" % _tex_font_size(b["size"]),
        "--variable", "geometry:paperwidth=%smm" % pg["w_mm"],
        "--variable", "geometry:paperheight=%smm" % pg["h_mm"],
        "--variable", "geometry:top=%smm" % pg["m_top"],
        "--variable", "geometry:bottom=%smm" % pg["m_bottom"],
        "--variable", "geometry:left=%smm" % pg["m_left"],
        "--variable", "geometry:right=%smm" % pg["m_right"],
        "--variable", "geometry:headheight=12pt",
        "--variable", "geometry:headsep=18pt",
        "--variable", "geometry:footskip=24pt",
        "--variable", "colorlinks=true",
    ]
    if two_column(o):
        # Pandoc 默认 LaTeX 模板会把 classoption 拼进 \documentclass[...]
        args += ["--variable", "classoption=twocolumn"]
        tpl = paths.resource("engine", "templates", "latex-2col.template")
        if os.path.isfile(tpl):
            args += ["--template", tpl]
    if o["toc"]["on"]:
        args += ["--toc", "--toc-depth=%d" % o["toc"]["depth"],
                 "--variable", "toc-title=" + o["toc"]["title"]]
    if o["number_sections"]:
        args.append("--number-sections")
    if o["extra"]["shift_heading"]:
        args += ["--shift-heading-level-by=%d" % o["extra"]["shift_heading"]]
    return args


def _balanced(s: str, start: int, open_ch: str = "{", close_ch: str = "}") -> int:
    """返回与 s[start] 匹配的右括号位置，用于解析可能嵌套的 LaTeX 参数。"""
    if start >= len(s) or s[start] != open_ch:
        return -1
    depth = 0
    for i in range(start, len(s)):
        if s[i] == open_ch:
            depth += 1
        elif s[i] == close_ch:
            depth -= 1
            if depth == 0:
                return i
    return -1


def _longtable_to_table(block: str) -> str:
    """把 Pandoc 的 longtable 改成普通 table + tabular。

    longtable 不能在 twocolumn 模式中使用；普通 table 是单栏浮动体，
    正好符合学术论文里“表格放在某一栏内”的常见做法。
    """
    b = block.find("\\begin{longtable}")
    if b < 0:
        return block
    p = b + len("\\begin{longtable}")
    # 跳过可选参数 []
    while p < len(block) and block[p] in " \t\r\n":
        p += 1
    if block[p:p + 1] == "[":
        q = block.find("]", p)
        if q < 0:
            return block
        p = q + 1
        while p < len(block) and block[p] in " \t\r\n":
            p += 1
    if block[p:p + 1] != "{":
        return block
    spec_end = _balanced(block, p)
    if spec_end < 0:
        return block
    spec = block[p + 1:spec_end]
    body_end = block.find("\\end{longtable}", spec_end)
    if body_end < 0:
        return block
    body = block[spec_end + 1:body_end]

    cap = ""
    m = re.search(r"\\caption\{(.*?)\}(?:\\label\{([^}]*)\})?", body, re.S)
    if m:
        cap = "\\caption{%s}\n" % m.group(1)
        if m.group(2):
            cap += "\\label{%s}\n" % m.group(2)
        body = body[:m.start()] + body[m.end():]

    # 去掉 longtable 的分页控制标记；简单的 pipe table 通常没有 endfirsthead。
    body = re.sub(r"\\endfirsthead.*?\\endhead", "", body, flags=re.S)
    body = re.sub(r"\\(?:endfirsthead|endhead|endfoot|endlastfoot)\b", "", body)
    body = body.replace("\\noalign{}", "")
    body = body.strip()

    # 列数多的表放到跨栏浮动体 table*；普通表留在单栏，保证阅读顺序。
    ncols = 0
    for line in body.splitlines():
        if "&" in line and "\\\\" in line:
            ncols = line.count("&") + 1
            break
    wide = ncols > 4
    env = "table*" if wide else "table"
    pos = "[t]" if wide else "[htbp]"
    maxw = "\\textwidth" if wide else "\\linewidth"
    return (
        "\\begin{%s}%s\n\\centering\n%s"
        "\\begin{adjustbox}{max width=%s}\n"
        "\\begin{tabular}{%s}\n%s\n\\end{tabular}\n"
        "\\end{adjustbox}\n\\end{%s}\n"
        % (env, pos, cap, maxw, spec, body, env)
    )


def postprocess_two_column_tex(tex: str) -> str:
    """双栏专用 LaTeX 后处理：目前先解决 longtable 与 twocolumn 冲突。"""
    out = []
    pos = 0
    marker = "\\begin{longtable}"
    while True:
        i = tex.find(marker, pos)
        if i < 0:
            out.append(tex[pos:])
            break
        out.append(tex[pos:i])
        end = tex.find("\\end{longtable}", i)
        if end < 0:
            out.append(tex[i:])
            break
        end += len("\\end{longtable}")
        out.append(_longtable_to_table(tex[i:end]))
        pos = end
    return "".join(out)


def _tex_font_size(pt: float) -> int:
    """ctexart 只接受 10/11/12pt 三档，就近取整并保证正文可读。"""
    if pt <= 10.5:
        return 10
    if pt <= 11.5:
        return 11
    return 12
