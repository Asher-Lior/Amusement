"""转换编排：拼装 pandoc 命令行、执行、收集产物。"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import zipfile

from . import authors as authors_engine
from . import docx as docx_engine
from . import html as html_engine
from . import imagefit
from . import latex as latex_engine
from . import metafile
from . import tools
from . import webpdf
from .opts import effective_columns

TARGET_EXT = {
    "docx": "docx", "pdf": "pdf", "latex": "tex",
    "html": "html", "epub": "epub", "pptx": "pptx",
    "odt": "odt", "rtf": "rtf", "markdown": "md",
}

HIGHLIGHT_MAP = {
    "tango": "tango",
    "breezedark": "breezedark",
    "monochrome": "monochrome",
}

PANDOC_FORMAT = "markdown+smart+tex_math_dollars+pipe_tables+footnotes+strikeout+task_lists"


class ConvertError(Exception):
    def __init__(self, message: str, log: str = "", cmd: list[str] | None = None):
        super().__init__(message)
        self.message = message
        self.log = log
        self.cmd = cmd or []


def which_pandoc() -> str | None:
    return tools.which_pandoc()


def pandoc_version() -> str:
    exe = which_pandoc()
    if not exe:
        return ""
    try:
        rc, out, _err = tools.run_capture_text([exe, "--version"], timeout=20)
    except Exception:  # noqa: BLE001
        return ""
    lines = out.splitlines()
    if rc != 0 or not lines:
        return ""
    return lines[0].strip()


def tool_dirs() -> list[str]:
    return tools.tool_dirs()


def has_exe(name: str) -> bool:
    return tools.has_exe(name)


def safe_stem(name: str) -> str:
    stem = os.path.splitext(os.path.basename(name.replace("\\", "/")))[0]
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", stem).strip(" .")
    return (stem or "document")[:80]


# 作者类元数据一律不进入产物：pandoc 会用 Author/Date 样式单独成段，
# 多作者、单位、邮箱混在一起时排版很难看，Word 和 HTML 都不稳定。
_AUTHOR_KEYS = {"author", "authors", "affiliation", "affiliations", "email", "orcid"}


def strip_author_meta(md_text: str) -> str:
    """删掉文档开头 YAML front matter 里的作者类字段（只处理头部块，不动正文）。"""
    text = str(md_text or "")
    lines = text.split("\n")
    if not lines or lines[0].strip() not in ("---", "---\r"):
        return text
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() in ("---", "...", "---\r"):
            end = i
            break
    if end is None:
        return text

    out = [lines[0]]
    skipping = False
    for ln in lines[1:end]:
        if skipping and (not ln.strip() or ln[:1] in (" ", "\t", "-")):
            continue
        skipping = False
        m = re.match(r"^([A-Za-z][\w\-]*)\s*:", ln)
        if m and m.group(1).lower() in _AUTHOR_KEYS:
            skipping = True
            continue
        out.append(ln)
    out.extend(lines[end:])
    return "\n".join(out)


def clean_markdown(md_text: str, o: dict) -> str:
    """转换/预览前的统一清洗：YAML 作者字段 + 标题下的作者/单位/页脚信息块。"""
    text = strip_author_meta(md_text)
    if (o.get("extra") or {}).get("strip_author", True):
        text, _removed = authors_engine.strip_author_block(text)
    return text


def _write_meta(o: dict, workdir: str) -> str | None:
    m = o["meta"]
    rows = []
    for key in ("title", "subtitle", "date", "abstract", "keywords"):
        val = (m.get(key) or "").strip()
        if not val:
            continue
        rows.append("%s: %s" % (key, _yaml(val)))
    if o["toc"]["on"]:
        rows.append("toc-title: %s" % _yaml(o["toc"]["title"] or "目录"))
    if not rows:
        return None
    path = os.path.join(workdir, "meta.yaml")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(rows) + "\n")
    return path


def _yaml(s: str) -> str:
    # JSON 字符串同时是合法的 YAML 双引号标量，能安全处理换行、引号和反斜杠。
    return json.dumps(str(s), ensure_ascii=False)


def _pdf_engine(o: dict) -> str:
    """双栏 PDF 必须走 TeX；Web 打印无法可靠处理跨栏摘要和分页。"""
    engine = str((o.get("extra") or {}).get("pdf_engine") or "web").lower()
    if o.get("target") != "pdf" or effective_columns(o) != 2:
        return engine
    if engine in ("xelatex", "lualatex"):
        return engine
    for cand in ("xelatex", "lualatex"):
        if tools.has_exe(cand):
            return cand
    return ""


def _resource_arg(source_dir: str) -> list[str]:
    """把 md 所在目录及其上级加入 pandoc 资源搜索路径。

    兼容两种常见组织方式：图片在 md 同级的 assets/，或图片在项目根目录的 assets/
    而 md 放在 docs/ 子目录。路径用平台分隔符连接，pandoc 会依次查找。
    """
    d = str(source_dir or "").strip()
    if not d or not os.path.isdir(d):
        return []
    d = os.path.abspath(d)
    paths = [d]
    parent = os.path.dirname(d)
    for _ in range(2):  # 最多向上两级，覆盖 docs/ 这类结构
        if not parent or parent == os.path.dirname(parent):
            break
        paths.append(parent)
        parent = os.path.dirname(parent)
    sep = ";" if os.name == "nt" else ":"
    return ["--resource-path=" + sep.join(paths)]


def build_command(md_path: str, o: dict, out_path: str, workdir: str,
                  source_dir: str = "", tex_only: bool = False) -> list[str]:
    workdir = os.path.abspath(workdir)
    target = o["target"]
    args: list[str] = [which_pandoc() or "pandoc", md_path, "-f", PANDOC_FORMAT,
                       "-o", out_path, "--wrap=preserve"]
    args += _resource_arg(source_dir)

    meta = _write_meta(o, workdir)
    if meta:
        args += ["--metadata-file", meta]

    if o["extra"]["shift_heading"]:
        args += ["--shift-heading-level-by=%d" % o["extra"]["shift_heading"]]

    if target in ("docx", "pdf", "latex", "html", "epub"):
        if o["toc"]["on"] and target != "epub":
            args += ["--toc", "--toc-depth=%d" % o["toc"]["depth"]]
        elif target == "epub":
            args += ["--toc", "--toc-depth=%d" % o["toc"]["depth"]]
        if o["number_sections"]:
            args.append("--number-sections")

    if target in ("docx", "pdf", "latex", "html"):
        if o["extra"]["highlight"]:
            args += ["--syntax-highlighting=%s" % HIGHLIGHT_MAP.get(o["code"]["theme"], "tango")]
        else:
            args.append("--no-highlight")

    if target == "docx":
        ref = os.path.join(workdir, "reference.docx")
        docx_engine.build_reference_docx(o, ref)
        args += ["--reference-doc", ref]

    elif target == "pptx":
        args += ["--slide-level=%d" % o["slide"]["level"]]

    elif target in ("pdf", "latex"):
        header = os.path.join(workdir, "header.tex")
        latex_engine.write_header(o, header)
        args += latex_engine.pandoc_args(o, header)
        if target == "pdf":
            if tex_only:
                # 先产出 .tex，做 longtable 等后处理，再由调用方编译。
                args.append("--standalone")
            else:
                engine = _pdf_engine(o) or "xelatex"
                if engine == "pdflatex":
                    # pdflatex 不支持中文，退回 xelatex 以免产出乱码
                    engine = "xelatex"
                args += ["--pdf-engine=%s" % engine]
                if engine == "xelatex":
                    args += ["--pdf-engine-opt=-interaction=nonstopmode"]
            args += ["-V", "CJKmainfont=" + o["body"]["font_cjk"]]
        else:
            args.append("--standalone")

    elif target == "html":
        css_path = os.path.join(workdir, "doc.css")
        with open(css_path, "w", encoding="utf-8") as f:
            f.write(html_engine.build_css(o))
        args += ["--standalone", "--embed-resources", "--css=doc.css"]

    elif target == "epub":
        css_path = os.path.join(workdir, "doc.css")
        with open(css_path, "w", encoding="utf-8") as f:
            f.write(html_engine.build_css(o))
        args += ["--css", "doc.css"]

    elif target == "markdown":
        # 输出的 .md 要是「干净可再编辑」的：ATX 标题、管道表、不做硬换行
        args += ["-t", "markdown+pipe_tables+tex_math_dollars+footnotes+strikeout"
                       "+task_lists+smart+raw_html",
                 "--wrap=none", "--markdown-headings=atx"]

    return args


def run_pandoc(args: list[str], cwd: str, timeout: int = 300) -> tuple[int, str]:
    env = tools.subprocess_env()
    try:
        rc, out, err = tools.run_capture_text(args, cwd=cwd, timeout=timeout, env=env)
    except subprocess.TimeoutExpired:
        raise ConvertError("转换超时（超过 %d 秒）" % timeout, "pandoc 长时间未返回，请检查文档或降低复杂度。" , args)
    except FileNotFoundError:
        raise ConvertError("找不到 pandoc，请先安装并确保它在 PATH 中。", "", args)
    log = (out + err).strip()
    return rc, log


def _convert_two_column_pdf(md_path: str, o: dict, out_dir: str, stem: str,
                            source_dir: str = "") -> dict:
    """双栏 PDF：pandoc 先产 tex，后处理 longtable，再 XeLaTeX 编译。"""
    tex_name = stem + ".tex"
    tex_path = os.path.join(out_dir, tex_name)
    args = build_command(md_path, o, tex_name, out_dir, source_dir=source_dir, tex_only=True)
    code, log = run_pandoc(args, out_dir)
    if code != 0 or not os.path.exists(tex_path) or os.path.getsize(tex_path) == 0:
        raise ConvertError("生成 LaTeX 失败（退出码 %d）" % code, _clean_log(log), args)

    with open(tex_path, encoding="utf-8", errors="replace") as f:
        tex = f.read()
    fixed = latex_engine.postprocess_two_column_tex(tex)
    if fixed != tex:
        with open(tex_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(fixed)

    engine = _pdf_engine(o) or "xelatex"
    cmd = [engine, "-interaction=nonstopmode", "-halt-on-error", tex_name]
    env = tools.subprocess_env()
    # 让 xelatex 也能找到 md 所在目录里的相对图片
    tex_paths = [out_dir, os.path.abspath(source_dir or out_dir), os.getcwd()]
    env["TEXINPUTS"] = os.pathsep.join(tex_paths) + os.pathsep
    compile_log = ""
    for _ in range(2):  # 第二遍处理目录、交叉引用和页码
        try:
            rc, tex_out, tex_err = tools.run_capture_text(
                cmd, cwd=out_dir, timeout=300, env=env)
        except FileNotFoundError:
            raise ConvertError("找不到 %s，请安装 TeX Live / MiKTeX。" % engine, "", cmd)
        except subprocess.TimeoutExpired:
            raise ConvertError("PDF 编译超时（超过 300 秒）。", "", cmd)
        compile_log = (tex_out + tex_err).strip()
        if rc != 0:
            raise ConvertError("PDF 编译失败（%s，退出码 %d）" % (engine, rc),
                               _clean_log(compile_log), cmd)

    pdf_name = stem + ".pdf"
    pdf_path = os.path.join(out_dir, pdf_name)
    if not os.path.exists(pdf_path) or os.path.getsize(pdf_path) < 4:
        raise ConvertError("PDF 编译完成但未生成文件。", _clean_log(compile_log), cmd)
    with open(pdf_path, "rb") as f:
        if f.read(4) != b"%PDF":
            raise ConvertError("生成的 PDF 文件头无效。", _clean_log(compile_log), cmd)

    return {
        "path": pdf_path,
        "name": pdf_name,
        "log": _clean_log("\n".join(x for x in (log, compile_log) if x)),
        "cmd": format_cmd(args) + "\n" + " ".join(cmd),
    }


def _collect_md_media(md_path: str, base_dirs: list[str], out_dir: str) -> list[str]:
    """Markdown 导出专用：把引用到的本地图片收进 <out>/media，引用改成 media/xxx。

    导出的 .md 会被单独下载，原来的相对路径（指向 imports 目录）在一个新目录里
    是断的。收进来之后和 .md 一起打包成 zip 才是能直接用的。
    """
    try:
        with open(md_path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return []

    media_dir = os.path.join(out_dir, "media")
    used: dict[str, int] = {}
    copied: list[str] = []

    def repl(m):
        head, raw_group, tail_space, tail, attrs = (m.group(1), m.group(2), m.group(3),
                                                    m.group(4), m.group(5))
        raw = raw_group.strip().strip("<>")
        low = raw.lower()
        if not raw or low.startswith(("data:", "http:", "https:", "mailto:", "file:", "#")):
            return m.group(0)
        src = ""
        for d in base_dirs:
            if not d:
                continue
            cand = raw if os.path.isabs(raw) else os.path.join(d, raw.replace("/", os.sep))
            if os.path.isfile(cand):
                src = os.path.abspath(cand)
                break
        if not src:
            return m.group(0)

        os.makedirs(media_dir, exist_ok=True)
        name = os.path.basename(src)
        stem, ext = os.path.splitext(name)
        n = used.get(name, 0)
        used[name] = n + 1
        if n:
            name = "%s-%d%s" % (stem, n + 1, ext)
        dst = os.path.join(media_dir, name)
        if os.path.abspath(dst) != src:
            try:
                shutil.copy2(src, dst)
            except OSError:
                return m.group(0)
            copied.append(dst)
        ref = "media/" + name
        if " " in ref:
            ref = "<%s>" % ref
        return head + ref + (tail_space or "") + tail + (attrs or "")

    new_text = imagefit.rewrite_images(text, repl)
    if new_text != text:
        with open(md_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(new_text)
    return copied


def convert_one(md_text: str, o: dict, out_dir: str, stem: str,
                source_dir: str = "") -> dict:
    """转换单个文档，返回 {path, name, log, cmd}。"""
    out_dir = os.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    md_path = os.path.join(out_dir, stem + ".md")
    md_text = clean_markdown(md_text, o)
    # Word 里的 WMF/EMF 矢量图 pandoc 和 LaTeX 都不认，必须在交给 pandoc 之前
    # 转成 PNG；PDF / LaTeX 目标下转不出来的图退化成占位文字，否则整篇会挂。
    md_text, dropped_images = metafile.fix_markdown(
        md_text, [source_dir, out_dir], drop_missing=o["target"] in ("pdf", "latex"))
    md_text = imagefit.autofit_markdown(md_text, o, source_dir, out_dir)
    with open(md_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(md_text)

    if o["target"] == "pdf" and effective_columns(o) == 2:
        engine = _pdf_engine(o)
        if not engine:
            raise ConvertError(
                "双栏 PDF 需要 XeLaTeX 或 LuaLaTeX。\n"
                "当前环境没有可用的 TeX 引擎；请安装 TeX Live / MiKTeX，"
                "或把分栏切回单栏后使用 Web 引擎。")
        o["extra"]["pdf_engine"] = engine

    if o["target"] == "pdf" and effective_columns(o) == 2:
        return _convert_two_column_pdf(md_path, o, out_dir, stem, source_dir=source_dir)

    if o["target"] == "pdf" and o["extra"]["pdf_engine"] == "web":
        if webpdf.find_browser():
            try:
                result = _convert_web_pdf(o, out_dir, stem, md_path, source_dir=source_dir)
                return result
            except ConvertError as web_exc:
                # Web 打印偶尔会失败（Edge 实例占用、组策略、目标文件被锁等）。
                # 若本机有 XeLaTeX，自动降级重试，让用户无感拿到 PDF。
                if tools.has_exe("xelatex"):
                    fallback = dict(o)
                    fallback["extra"] = dict(o["extra"])
                    fallback["extra"]["pdf_engine"] = "xelatex"
                    try:
                        # 递归走通用 LaTeX 路径；md 已写好，直接复用
                        ext = TARGET_EXT.get("pdf", "pdf")
                        out_name = "%s.%s" % (stem, ext)
                        out_path = os.path.join(out_dir, out_name)
                        args = build_command(md_path, fallback, out_name, out_dir, source_dir=source_dir)
                        code, log = run_pandoc(args, out_dir)
                        if code == 0 and os.path.exists(out_path) and os.path.getsize(out_path) > 0:
                            result = {
                                "path": out_path, "name": out_name,
                                "log": "Web 打印失败，已自动改用 XeLaTeX 生成。\n" + _clean_log(log),
                                "cmd": "",
                            }
                            return result
                    except Exception:
                        pass  # 降级也失败则抛出原始 Web 错误
                raise web_exc
        o["extra"]["pdf_engine"] = "xelatex"   # 没有 Chromium 内核时回退

    ext = TARGET_EXT.get(o["target"], "docx")
    out_name = "%s.%s" % (stem, ext)
    out_path = os.path.join(out_dir, out_name)
    args = build_command(md_path, o, out_name, out_dir, source_dir=source_dir)
    code, log = run_pandoc(args, out_dir)
    if code != 0 or not os.path.exists(out_path) or os.path.getsize(out_path) == 0:
        log = _clean_log(log)
        raise ConvertError("转换失败（退出码 %d）" % code, log, args)

    if o["target"] == "docx":
        docx_engine.postprocess_docx(out_path, o)
    elif o["target"] == "html":
        _wrap_html_file(out_path, o)

    media: list[str] = []
    if o["target"] == "markdown":
        media = _collect_md_media(out_path, [source_dir, out_dir], out_dir)

    note = ""
    if dropped_images:
        note = ("提示：%d 张 WMF/EMF 矢量图无法栅格化，已用占位文字代替（%s）。"
                "需要保留图片的话，请在 Word 里把图片另存为 PNG 再插入。"
                % (len(set(dropped_images)), "、".join(sorted(set(dropped_images))[:3])))
    if o["target"] == "pptx":
        note = "提示：PPTX 由 pandoc 原生生成，版式随 PowerPoint 默认主题；可用「分页标题层级」控制每页。"
    elif (o["target"] == "latex" or (o["target"] == "pdf" and o["extra"]["pdf_engine"] != "web")) \
            and o["table"]["style"] != "three_line":
        note = "提示：LaTeX 引擎的表格固定为三线表；需要全框线/横线表/隔行底色时，请把 PDF 引擎切换到 Web。"

    return {
        "path": out_path,
        "name": out_name,
        "media": media,
        "log": "\n".join(x for x in (note, _clean_log(log)) if x),
        "cmd": format_cmd(args),
    }


def _wrap_html_file(path: str, o: dict) -> None:
    """把 HTML 正文包进 .page 纸张容器，打开文件即为分页纸张效果。"""
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return
    text = re.sub(r"<body([^>]*)>", r"<body\1>\n<div class=\"page\">", text, count=1)
    text = text.replace("</body>", "</div>\n</body>", 1)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def _clean_log(log: str) -> str:
    lines = [ln for ln in log.splitlines() if ln.strip()]
    if len(lines) > 60:
        lines = lines[:40] + ["... 省略 %d 行 ..." % (len(lines) - 50)] + lines[-10:]
    return "\n".join(lines)


def format_cmd(args: list[str]) -> str:
    """生成可直接复制执行的命令行（Windows 友好）。"""
    parts = []
    for a in args:
        if a == args[0]:
            parts.append("pandoc")
        elif re.search(r'[\s"&|<>^]', a):
            parts.append('"%s"' % a)
        else:
            parts.append(a)
    return " ".join(parts)


def zip_outputs(paths: list[str], zip_path: str, arcs: dict[str, str] | None = None) -> str:
    """打包产物。重名文件自动加序号，避免 zip 里出现重复条目。

    arcs 用于指定个别文件的归档路径（例如 media/xxx.png）。
    """
    arcs = arcs or {}
    used: dict[str, int] = {}
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for p in paths:
            if not os.path.exists(p):
                continue
            arc = arcs.get(p)
            if arc:
                z.write(p, arc)
                continue
            base = os.path.basename(p)
            stem, ext = os.path.splitext(base)
            n = used.get(base, 0)
            used[base] = n + 1
            arc = base if n == 0 else "%s-%d%s" % (stem, n + 1, ext)
            z.write(p, arc)
    return zip_path


def preview_html(md_text: str, o: dict, workdir: str, source_dir: str = "") -> dict:
    """生成预览片段：只跑一次 pandoc 拿 HTML 结构，样式由前端注入。"""
    workdir = os.path.abspath(workdir)
    os.makedirs(workdir, exist_ok=True)
    md_path = os.path.join(workdir, "preview.md")
    md_text = clean_markdown(md_text, o)
    # 预览同样要把 wmf 换成 png，否则右栏是一排碎图标
    md_text, _dropped = metafile.fix_markdown(md_text, [source_dir, workdir])
    md_text = imagefit.autofit_markdown(md_text, o, source_dir, workdir)
    with open(md_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(md_text)
    args = [which_pandoc() or "pandoc", md_path, "-f", PANDOC_FORMAT, "-t", "html5",
            "--wrap=none", "--embed-resources"]
    args += _resource_arg(source_dir)
    if o["toc"]["on"]:
        args += ["--toc", "--toc-depth=%d" % o["toc"]["depth"]]
    if o["number_sections"]:
        args.append("--number-sections")
    if o["extra"]["highlight"]:
        args += ["--syntax-highlighting=%s" % HIGHLIGHT_MAP.get(o["code"]["theme"], "tango")]
    else:
        args.append("--no-highlight")
    if o["extra"]["shift_heading"]:
        args += ["--shift-heading-level-by=%d" % o["extra"]["shift_heading"]]
    try:
        # 用临时文件收输出，避免线程化服务里管道句柄被污染
        rc, out, err = tools.run_capture_text(args, cwd=workdir, timeout=60)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "预览渲染超时", "html": "", "css": ""}
    log = err.strip()
    if rc != 0:
        return {"ok": False, "error": _clean_log(log) or "预览渲染失败", "html": "", "css": ""}
    body = out
    if effective_columns(o) == 2:
        # 双栏预览：标题区在栏外，正文进入两栏容器。
        body = '<div class="paper-columns">\n%s\n</div>' % body
    titleblock = _title_block(o)
    return {"ok": True, "html": titleblock + body,
            "css": html_engine.build_css(o), "log": _clean_log(log)}


def _title_block(o: dict) -> str:
    m = o["meta"]
    if not (m.get("title") or m.get("date")):
        return ""
    parts = ['<header id="title-block-header">']
    if m.get("title"):
        parts.append('<h1 class="title">%s</h1>' % _esc(m["title"]))
    if m.get("subtitle"):
        parts.append('<p class="subtitle">%s</p>' % _esc(m["subtitle"]))
    if m.get("date"):
        parts.append('<p class="date">%s</p>' % _esc(m["date"]))
    if (m.get("abstract") or "").strip():
        label = "摘要" if str(m.get("lang") or "").lower().startswith("zh") else "Abstract"
        text = _esc(m["abstract"]).replace("\r\n", "\n").replace("\n\n", "</p><p>")
        text = text.replace("\n", "<br>")
        parts.append('<div class="abstract"><div class="abstract-title">%s</div>'
                     '<p>%s</p></div>' % (label, text))
    parts.append("</header>")
    return "\n".join(parts) + "\n"


def _esc(s: str) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _convert_web_pdf(o: dict, out_dir: str, stem: str, md_path: str,
                     source_dir: str = "") -> dict:
    """HTML → Chromium 打印。样式与预览完全一致，速度远快于 LaTeX。"""
    browser = webpdf.find_browser()
    if not browser:
        raise ConvertError(
            "未找到 Chromium 内核浏览器（Edge / Chrome）。\n"
            "请改用 XeLaTeX 引擎，或安装 Edge 后重试。")

    css_path = os.path.join(out_dir, "doc.css")
    with open(css_path, "w", encoding="utf-8") as f:
        f.write(html_engine.build_css(o))

    html_name = stem + ".pdf.html"
    args = [which_pandoc() or "pandoc", md_path, "-f", PANDOC_FORMAT,
            "-o", html_name, "--wrap=preserve",
            "--standalone", "--embed-resources", "--css=doc.css", "--math-method=mathml"]
    args += _resource_arg(source_dir)
    meta = _write_meta(o, out_dir)
    if meta:
        args += ["--metadata-file", meta]
    if o["toc"]["on"]:
        args += ["--toc", "--toc-depth=%d" % o["toc"]["depth"]]
    if o["number_sections"]:
        args.append("--number-sections")
    if o["extra"]["highlight"]:
        args += ["--syntax-highlighting=%s" % HIGHLIGHT_MAP.get(o["code"]["theme"], "tango")]
    else:
        args.append("--no-highlight")
    if o["extra"]["shift_heading"]:
        args += ["--shift-heading-level-by=%d" % o["extra"]["shift_heading"]]

    code, log = run_pandoc(args, out_dir)
    html_path = os.path.join(out_dir, html_name)
    if code != 0 or not os.path.exists(html_path):
        raise ConvertError("生成 HTML 失败（退出码 %d）" % code, _clean_log(log), args)

    pdf_name = stem + ".pdf"
    pdf_path = os.path.join(out_dir, pdf_name)
    bcode, blog = webpdf.print_pdf(browser, html_path, pdf_path)
    if bcode != 0:
        hint = ("PDF 打印失败：浏览器未能生成 PDF。\n"
                "可尝试：① 换用 XeLaTeX 引擎（增强 → PDF 引擎）重新导出；\n"
                "② 关闭其它 Edge/Chrome 窗口后重试；\n"
                "③ 检查输出目录是否有写入权限。\n"
                "浏览器原始输出：" + (blog or "（无）"))
        raise ConvertError("PDF 打印失败", hint, args)

    cmd_text = ("pandoc \"%s\" -o \"%s\" --standalone --embed-resources --css=doc.css --mathml\n"
                "\"%s\" --headless=new --print-to-pdf=\"%s\" \"file://%%s\"") % (
                    os.path.basename(md_path), html_name, browser, pdf_name)
    return {
        "path": pdf_path,
        "name": pdf_name,
        "log": _clean_log(log),
        "cmd": cmd_text,
    }


