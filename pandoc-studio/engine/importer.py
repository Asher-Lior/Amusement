"""把任意受支持的文档读成 Markdown。

本工具的定位是「Markdown 作为中间态」：pandoc 能读的格式先转成 Markdown，
再统一走排版流程导出成 Word / PDF / PPT / 电子书。PDF 例外 —— 它常常没有
可用的文字层，交给视觉模型逐页识别（见 pdf2md.py）。

转换产生的图片放在用户目录下的 imports/<时间戳>_<文件名>/media，
Markdown 里保持相对路径，前端拿到 dir 后就能解析。
"""
from __future__ import annotations

import hashlib
import html as _html
import os
import re
import time

from . import converter, metafile, paths

# 直接按文本读取，不需要 pandoc
TEXT_EXT = {".md", ".markdown", ".mdown", ".mkd", ".txt"}

# pandoc 的输入格式名
PANDOC_IN = {
    ".docx": "docx",
    ".odt": "odt",
    ".epub": "epub",
    ".html": "html",
    ".htm": "html",
    ".rtf": "rtf",
    ".tex": "latex",
    ".latex": "latex",
    ".rst": "rst",
    ".org": "org",
    ".textile": "textile",
    ".ipynb": "ipynb",
    ".csv": "csv",
    ".tsv": "tsv",
    ".opml": "opml",
    ".mediawiki": "mediawiki",
    ".wiki": "mediawiki",
    ".docbook": "docbook",
}

SUPPORTED_HINT = "docx / odt / epub / html / rtf / csv / tsv / tex / rst / org / ipynb"

# 这些扩展名需要 pandoc 读，前端不能按文本读（docx / odt / epub 本质是 zip，
# readAsText 出来就是乱码）。保留一份给前端做分流。
BINARY_EXT = tuple(PANDOC_IN)

# 老版 Word 的 .doc 是 OLE 复合文档，pandoc 读不了，只能提示另存
LEGACY_HINT = {
    ".doc": "Word 97-2003 的 .doc 不能直接读（它不是 zip 包）。请用 Word / WPS 打开后「另存为」.docx，再拖进来。",
    ".wps": "WPS 的 .wps 不能直接读，请另存为 .docx 或 .odt。",
    ".pages": "Pages 的 .pages 不能直接读，请导出为 .docx 或 .pdf。",
}


def _stem(name: str) -> str:
    stem = os.path.splitext(name)[0] or "document"
    stem = re.sub(r"[\\/:*?\"<>|]+", "_", stem).strip(" ._") or "document"
    return stem[:60]


def _read_text(path: str) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read()
        except UnicodeDecodeError:
            continue
        except OSError:
            break
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        return f.read()


_TAG_RE = re.compile(r"<[^>]+>")
_FIGURE_RE = re.compile(
    r"<figure[^>]*>\s*<img([^>]*?)/?>\s*(?:<figcaption[^>]*>(.*?)</figcaption>\s*)?</figure>",
    re.S | re.I,
)
_IMG_RE = re.compile(r"<img([^>]*?)/?>", re.I)
_ATTR_SRC = re.compile(r'src\s*=\s*["\']([^"\']+)["\']', re.I)
_ATTR_ALT = re.compile(r'alt\s*=\s*["\']([^"\']*)["\']', re.I)


def _clean_inline(s: str) -> str:
    """去掉 HTML 标签、还原实体，压成一行（图片标题不能跨行）。"""
    return re.sub(r"\s+", " ", _html.unescape(_TAG_RE.sub("", s or ""))).strip()


def _html_images_to_md(text: str) -> str:
    """把 pandoc 输出的 <figure>/<img> 换成 Markdown 图片语法。

    pandoc 的 markdown writer 遇到带图注的 Figure 会写成 HTML —— 再导出
    docx 时 raw HTML 会被丢掉，图片就没了。这里改回 ![标题](路径)。
    """
    def as_md(attrs: str, cap: str) -> str:
        src = _ATTR_SRC.search(attrs)
        if not src:
            return ""
        alt = _ATTR_ALT.search(attrs)
        label = _clean_inline(cap) or _clean_inline(alt.group(1) if alt else "")
        label = label.replace("[", "\\[").replace("]", "\\]")
        return "![%s](%s)" % (label, src.group(1))

    def fig(m):
        out = as_md(m.group(1), m.group(2) or "")
        return out or m.group(0)

    text = _FIGURE_RE.sub(fig, text)
    # 剩下的裸 <img>（没有 figure 包装）
    text = _IMG_RE.sub(lambda m: as_md(m.group(1), "") or m.group(0), text)
    return text


def to_markdown(path: str) -> dict:
    """读入任意受支持的文件，返回统一结构。

    {ok, kind, name, content, dir, converted, media, error}
    converted=True 表示经过 pandoc 转换，图片在 dir/media 下。
    """
    p = os.path.abspath(str(path or ""))
    if not p or not os.path.isfile(p):
        return {"ok": False, "error": "文件不存在：%s" % (path,)}
    ext = os.path.splitext(p)[1].lower()

    if ext in TEXT_EXT:
        try:
            if os.path.getsize(p) > 64 * 1024 * 1024:
                return {"ok": False, "error": "文件超过 64MB，无法打开"}
            text = _read_text(p)
        except OSError as e:
            return {"ok": False, "error": "读取失败：%s" % e}
        return {"ok": True, "kind": "md", "name": os.path.basename(p),
                "content": text, "dir": os.path.dirname(p), "converted": False}

    reader = PANDOC_IN.get(ext)
    if not reader:
        if ext in LEGACY_HINT:
            return {"ok": False, "error": LEGACY_HINT[ext]}
        return {"ok": False,
                "error": "不支持的格式 %s（可转换 %s）" % (ext or "（无扩展名）", SUPPORTED_HINT)}

    exe = converter.which_pandoc()
    if not exe:
        return {"ok": False, "error": "需要 pandoc 才能读取 %s 文件" % ext}

    stem = _stem(os.path.basename(p))
    # 同一个源文件固定落在一个目录：重复打开不会堆出一堆 imports 副本，
    # 也让前端「同名同目录 = 同一文档」的去重逻辑能生效
    tag = hashlib.md5(p.lower().encode("utf-8", "replace")).hexdigest()[:8]
    work = paths.user_dir("imports", "%s_%s" % (tag, stem))
    out = os.path.join(work, stem + ".md")
    args = [
        exe, p,
        "-f", reader,
        # 用 pandoc 自己的 markdown 而不是 gfm：gfm 会把带图注的图输出成
        # HTML <figure>，重新导出 docx 时 raw HTML 会被丢掉，图片就没了。
        # 禁用 link_attributes：否则会带上 Word 里的固定尺寸（{width="6.29in"}），
        # 之后按页宽自动缩放就失效了。
        "-t", "markdown-link_attributes+tex_math_dollars+pipe_tables"
              "+footnotes+strikeout+task_lists",
        "--wrap=none",
        # 相对路径 + cwd=work：图片提取到 work/media/xxx.png，
        # Markdown 里写 media/xxx.png，前端用 dir 解析就找得到
        "--extract-media=.",
        "-o", out,
    ]
    try:
        rc, log = converter.run_pandoc(args, work, timeout=180)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": "转换失败：%s" % e}

    if rc != 0 or not os.path.isfile(out):
        msg = (log or "").strip()
        msg = msg.splitlines()[-4:] and "\n".join(msg.splitlines()[-4:])
        return {"ok": False, "error": msg or "转换失败（pandoc 退出码 %d）" % rc}

    try:
        text = _read_text(out)
    except OSError as e:
        return {"ok": False, "error": "读取转换结果失败：%s" % e}
    text = _html_images_to_md(text)
    # Word 里的 WMF/EMF 转成 PNG 并改引用：否则后面导 PDF 时 LaTeX 量不出尺寸，
    # 整篇会以 「Cannot determine size of graphic」 失败
    text, wmf_dropped = metafile.fix_markdown(text, [work])
    if wmf_dropped:
        text += ("\n\n> 注意：有 %d 张 WMF 矢量图无法转换，已用占位文字代替。\n"
                 % len(set(wmf_dropped)))
    try:
        with open(out, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    except OSError:
        pass

    return {"ok": True, "kind": "md", "name": stem + ".md", "content": text,
            "origin": os.path.basename(p), "dir": work, "converted": True,
            "media": os.path.isdir(os.path.join(work, "media"))}


def to_markdown_bytes(raw: bytes, name: str) -> dict:
    """浏览器拖拽 / 文件选择拿不到绝对路径时走这里：字节先落到 inbox。

    inbox 文件名带内容哈希，同一个文件反复拖进来只会复用同一份，
    不会堆出一串临时副本。
    """
    base = os.path.basename(str(name or "").replace("\\", "/")).strip() or "document"
    stem = _stem(base)
    ext = os.path.splitext(base)[1].lower()

    if ext in TEXT_EXT:
        try:
            return {"ok": True, "kind": "md", "name": base,
                    "content": raw.decode("utf-8-sig", "replace"), "dir": "",
                    "converted": False}
        except Exception:  # noqa: BLE001
            return {"ok": False, "error": "读取文本失败"}

    if ext in LEGACY_HINT:
        return {"ok": False, "error": LEGACY_HINT[ext]}
    if ext not in PANDOC_IN:
        return {"ok": False,
                "error": "不支持的格式 %s（可转换 %s）" % (ext or "（无扩展名）", SUPPORTED_HINT)}
    if not raw:
        return {"ok": False, "error": "文件是空的"}

    tag = hashlib.md5(raw).hexdigest()[:8]
    tmp = os.path.join(paths.user_dir("inbox"), "%s_%s%s" % (tag, stem, ext))
    if not os.path.isfile(tmp) or os.path.getsize(tmp) != len(raw):
        part = tmp + ".part"
        with open(part, "wb") as f:
            f.write(raw)
        os.replace(part, tmp)

    res = to_markdown(tmp)
    # 展示名还原成用户看到的原始文件名，别把哈希前缀露出去
    if res.get("origin"):
        res["origin"] = base
    if res.get("name"):
        res["name"] = stem + ".md"
    return res
