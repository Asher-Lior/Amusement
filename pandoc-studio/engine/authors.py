"""识别并移除论文式「作者 / 单位 / 页脚」信息块。

PDF 转 Markdown 时，标题下面通常跟着一大坨与正文无关的内容：

    Dimitrios Trypogeorgos,$^{1,*}$ Antonio Gianfrate,$^{1}$ ... and Daniele Sanvitto$^{1}$
    $^{1}$CNR Nanotec, Institute of Nanotechnology, via Monteroni, 73100, Lecce, Italy
    ...
    $^{*}$Electronic address: xxx@yyy.it
    Received 12 May 2025; accepted 3 June 2025

这些段落进 Word 后会变成正文级的段落，缩进、行距、编号全乱。这里用保守规则把它们
认出来删掉：只有命中明确特征才动手，宁可漏删也不误删正文。

三个判据：
1. 作者行：一行里有 3 个以上上标标记（$^{1}$ / \\^{1} / <sup> / ¹），或者 2 个以上且
   逗号密集、结尾带 "and 姓名"。
2. 单位行：以上标标记或序号开头，且包含机构关键词（University / Institute / CNR /
   Dipartimento / Universität …）或「邮编 + 城市」。
3. 脚注行：邮箱、©、Received/Accepted + 年份、通讯作者说明等强特征。

只在「标题之后、Abstract/关键词/第一个标题之前」这段窗口里删，窗口外一律不动。
"""
from __future__ import annotations

import re

# 上标标记：只认「整个数学组就是一个上标」的形式（$^{1}$），
# 以及前面不是字母/数字的裸 ^{1}；这样 $x^{2}$ 这类正文公式不会被当成作者标记。
_SUP = re.compile(
    r"\$\^\{[^{}]{1,24}\}\$"                    # $^{1,*}$
    r"|(?<![\w\}\)\]])\^\{[^{}]{1,24}\}"        # ^{1}，排除 x^{2}
)

# 机构关键词（大小写不敏感）
_INST = re.compile(
    r"universit|institut|department|dept\.|dipartimento|laborator|centre|center"
    r"|school of|faculty|academy|college|polytechnic|hospital|observatory"
    r"|max[- ]planck|cnrs|riken|nist|nasa|infn|cnr\b|iit\b|inesc|weizmann"
    r"|zentrum|fakult|sezione|foundry|national laboratory|research council"
    r"|\bvia\b|\bstrasse\b|\bstreet\b|\broad\b|\bavenue\b"
    # 中文单位
    r"|大学|学院|研究院|研究所|实验室|研究中心|科学院|工程中心|附属医院|系\b"
    r"|公司|集团|医院",
    re.I,
)

# 国家/地区词：单位行常以它收尾
_COUNTRY = re.compile(
    r"\b(italy|italia|austria|germany|deutschland|france|spain|portugal|"
    r"netherlands|belgium|switzerland|sweden|norway|denmark|finland|poland|"
    r"czech|greece|turkey|russia|china|japan|korea|india|singapore|"
    r"canada|mexico|brazil|australia|israel|usa|u\.s\.a\.|united states|"
    r"united kingdom|uk|england|scotland)\b\.?$",
    re.I,
)

# 窗口终止：遇到摘要、关键词、正文首个标题就停
_STOP = re.compile(
    r"^(?:#{1,6}\s"
    r"|a\s*b\s*s\s*t\s*r\s*a\s*c\s*t\b|abstract\b|摘要\b|摘\s*要"
    r"|keywords?\b|key\s*words|关键词|index terms"
    r"|introduction\b|i\.\s+introduction"
    r"|1\.?\s+(?:introduction|methods?|results?|experiments?|theory|background"
    r"|discussion|conclusions?|related\s+work|references)\b)",
    re.I,
)

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def _sup_count(s: str) -> int:
    return len(_SUP.findall(s))


def _is_author_line(s: str) -> bool:
    if len(s) > 900:
        return False
    sups = _sup_count(s)
    commas = s.count(",") + s.count("，")
    if sups >= 3:
        return True
    # 两个作者时常见「A,$^{1}$ B$^{2}$」：没有 and，但整行没有句末标点
    if sups >= 2 and len(s) < 600 and not s.rstrip().endswith(("。", "．", ".")):
        return True
    if sups >= 2 and re.search(r"\band\b|&|、|和", s) and commas >= 2:
        return True
    if sups >= 2 and commas >= 6:
        return True
    # Unicode 上标（张三¹ 李四²）：要求足够密，避免 m² / m³ 之类的正文误判
    uni = len(re.findall(r"[⁰¹²³⁴⁵⁶⁷⁸⁹]", s))
    if uni >= 3 and commas >= 3:
        return True
    return False


def _is_affiliation_line(s: str) -> bool:
    if len(s) > 500:
        return False
    t = s.rstrip()
    if t.endswith(("。", "．")):
        return False
    # 以句号收尾的多半是正文/列表项；只有「…, Italy.」这类地址收尾才放过
    if t.endswith(".") and not _COUNTRY.search(t[:-1].strip()):
        return False
    head = t.lstrip()
    marked = re.match(
        r"^(?:\$\^\{[^{}]{1,20}\}\$|\^\{[^{}]{1,20}\}|<sup>[^<]{1,12}</sup>"
        r"|[\*†‡∗]|\d{1,2}[.、]?\s?|[¹²³⁴⁵⁶⁷⁸⁹])",
        head,
    )
    if not marked:
        return False
    if _INST.search(s):
        return True
    # 「, 73100, Lecce」这种邮编+城市
    if re.search(r"\b\d{4,5}\b", s) and re.search(r",\s*[A-Z][A-Za-zà-ÿ\-. ]+,?\s*\.?$", s):
        return True
    # 「, 北京 100190」
    if re.search(r"\d{6}", s) and re.search(r"[\u4e00-\u9fa5]{2,}\s*\d{6}", s):
        return True
    return False


def _is_footnote_line(s: str, strict: bool = True) -> bool:
    if len(s) > 220:
        return False
    t = s.strip()
    if re.match(r"^[\*†‡∗]\s*(?:e-?mail|electronic address|corresponding|tel\b)",
                t, re.I):
        return True
    # 中文期刊左下角固定栏目
    if re.match(r"^(?:\*?\s*(?:作者简介|通信作者|通讯作者|收稿日期|修回日期|"
                r"基金项目|基金资助|文章编号|中图分类号|文献标识码|DOI)\s*[:：])",
                t, re.I):
        return True
    if _EMAIL.search(t) and len(t) < 120 and not t.endswith(("。", "．")):
        return True
    if re.match(r"^(?:received|accepted|published|revised|online)\b", t, re.I) \
            and re.search(r"\b(?:19|20)\d{2}\b|\d{1,2}\s+[A-Z][a-z]+", t):
        return True
    if re.match(r"^(?:©|\(c\)|copyright\b)", t, re.I):
        return True
    if re.match(r"^(?:these authors contributed|equal(?:ly)? contribut|"
                r"present address|current address|also at\b)", t, re.I):
        return True
    if re.match(r"^this (?:work|research|study) (?:was|is) supported", t, re.I):
        return True
    if not strict:
        if re.match(r"^(?:arxiv|doi)\s*[:：]", t, re.I) and len(t) < 100:
            return True
    return False


def _next_is_affiliation(lines: list[str], j: int) -> bool:
    k = j + 1
    while k < len(lines) and not lines[k].strip():
        k += 1
    return k < len(lines) and _is_affiliation_line(lines[k].strip())


def strip_author_block(md: str) -> tuple[str, int]:
    """返回 (清理后的 Markdown, 被删掉的行数)。"""
    text = str(md or "")
    if not text.strip():
        return text, 0
    lines = text.split("\n")
    n = len(lines)

    # 前端 YAML 已由 converter.strip_author_meta 处理；这里从正文第一行开始
    i = 0
    while i < n and not lines[i].strip():
        i += 1
    if i >= n:
        return text, 0
    start = i + 1 if lines[i].lstrip().startswith("#") else i

    # 有些 PDF 的标题不是 Markdown 标题（纯文本一行）。若紧接着的那行像作者行，
    # 就把纯文本标题当作标题跳过，否则会整个块都识别不到。
    if not lines[i].lstrip().startswith("#") and not _is_author_line(lines[i].strip()):
        k = i + 1
        while k < n and not lines[k].strip():
            k += 1
        if k < n and _is_author_line(lines[k].strip()):
            start = k

    dropped: set[int] = set()
    saw = False
    j = start
    while j < n:
        raw = lines[j]
        s = raw.strip()
        if not s:
            j += 1
            continue
        if _STOP.match(s) or raw.lstrip().startswith("#"):
            break
        if _is_author_line(s) or _is_affiliation_line(s) or (saw and _is_footnote_line(s)):
            dropped.add(j)
            saw = True
            j += 1
            continue
        # 中文作者行（张三¹，李四²）上标不够密：只在「紧跟着单位行」时认它
        if (j == start and len(s) <= 200
                and re.search(r"[⁰¹²³⁴⁵⁶⁷⁸⁹]|\$\^\{|\^\{", s)
                and not s.rstrip().endswith(("。", "．", ".", "；"))
                and _next_is_affiliation(lines, j)):
            dropped.add(j)
            saw = True
            j += 1
            continue
        break

    if not dropped:
        return text, 0

    # 左下角那种脚注可能被排到摘要之后：只在首屏范围里补扫，且只认强特征
    window_end = min(n, start + 200)
    for k in range(start, window_end):
        if k in dropped:
            continue
        s = lines[k].strip()
        if not s or _STOP.match(s) or lines[k].lstrip().startswith("#"):
            continue
        if _is_footnote_line(s):
            dropped.add(k)

    kept = [ln for idx, ln in enumerate(lines) if idx not in dropped]
    out = "\n".join(kept)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out, len(dropped)
