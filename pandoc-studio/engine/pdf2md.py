"""PDF -> Markdown（保留公式 / 图片 / 表格 / 阅读顺序）。

思路：PDF 是"画好的纸"，没有段落/公式语义，所以逐页渲染成高清图，交给
DeepSeek 视觉模型重新理解成 Markdown + LaTeX；图片则从 PDF 里真实抽取
（栅格图直接取，矢量图按绘图簇裁剪），以 data URI 内嵌，保证后续 pandoc
转 docx/pdf 时图片不会丢。

公式编号单独处理：不用 \\tag（pandoc 转 docx 会丢），改用 \\qquad (n)
写在公式末尾，实测能稳定进入 Word 原生 OMML。
"""
from __future__ import annotations

import base64
import concurrent.futures as cf
import io
import os
import re
import time

try:  # PyMuPDF 新名字；旧环境退回 fitz
    import pymupdf as fitz
except Exception:  # noqa: BLE001
    try:
        import fitz  # type: ignore
    except Exception:  # noqa: BLE001
        fitz = None  # type: ignore

from . import deepseek

RENDER_DPI = 220          # 兼顾小字公式清晰度与请求体积
MIN_FIG_W = 90.0          # 图区最小宽（pt），过滤图标/分隔线
MIN_FIG_H = 70.0
MIN_FIG_AREA_RATIO = 0.03 # 图区至少占页面 3%
MAX_FIG_AREA_RATIO = 0.78 # 超过整页 78% 视为扫描页背景，不当插图
MERGE_GAP = 26.0          # 子图间距小于该值就合并成一个图区（覆盖组图行距）
MAX_FIG_WIDTH_PX = 1400   # 裁剪后最大宽度，控制内嵌体积
JPEG_QUALITY = 82         # 插图统一用 JPEG，照片体积仅为 PNG 的 1/8 左右

SYSTEM_PROMPT = """You are a rigorous PDF-page-to-Markdown converter for academic and technical documents.

Output rules:
1. READING ORDER: For two-column layouts read the LEFT column top-to-bottom completely, then the RIGHT column. Never interleave columns. Ignore running headers, footers, page numbers, DOI and copyright lines.
2. STRUCTURE: Map visual hierarchy to Markdown headings (#, ##, ###). Keep numbered/bulleted lists. Keep paragraph breaks.
3. FORMULAS: Convert every formula to LaTeX.
   - Inline: $...$
   - Display: $$...$$ on its own lines.
   - Use \\frac, \\sum, \\prod, \\int, \\argmin, \\argmax, ^{}, _{}, \\mathbf, \\mathcal, \\mathbb, \\Theta, \\mu, \\Sigma, \\pi, \\|...\\|, etc.
   - NUMBERED equations: do NOT use \\tag. Put the number INSIDE the display block at the end as \\qquad (N), e.g. $$ E=mc^2 \\qquad (3) $$
4. TABLES: Output GitHub pipe tables. Preserve header row and every cell. Do not turn tables into prose.
5. FIGURES: When the page contains figures/images, a manifest is provided. At the exact place a figure appears, output a standalone line [[FIGURE:k]] (k = its number), then the caption on the next line as normal text. Never describe the figure content yourself.
6. Do NOT add commentary, do NOT translate, do NOT summarize, do NOT wrap the whole answer in a code fence. Output only the converted Markdown body.
"""

USER_HINT = "Convert this page to Markdown following all rules. Preserve formulas as LaTeX and tables as pipe tables."


class PdfError(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def _available() -> bool:
    return fitz is not None


def page_count(pdf_bytes: bytes) -> int:
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        return doc.page_count
    finally:
        doc.close()


def _png_data_uri(png: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")


def _img_data_uri(img: bytes, mime: str = "image/jpeg") -> str:
    return "data:%s;base64,%s" % (mime, base64.b64encode(img).decode("ascii"))


def _render(page, dpi: int) -> bytes:
    zoom = dpi / 72.0
    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
    return pix.tobytes("png")


def _clip_png(page, rect, dpi: int, pad: float = 3.0) -> bytes:
    """按区域渲染插图；优先 JPEG 控制体积，失败再退 PNG。"""
    r = fitz.Rect(rect)
    r.x0 = max(0, r.x0 - pad)
    r.y0 = max(0, r.y0 - pad)
    r.x1 = min(page.rect.width, r.x1 + pad)
    r.y1 = min(page.rect.height, r.y1 + pad)
    if r.is_empty or r.width <= 0 or r.height <= 0:
        return b""
    zoom = dpi / 72.0
    width_px = r.width * zoom
    if width_px > MAX_FIG_WIDTH_PX:
        zoom *= MAX_FIG_WIDTH_PX / width_px
    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=r, alpha=False)
    try:
        return pix.tobytes("jpeg", jpg_quality=JPEG_QUALITY)
    except Exception:  # noqa: BLE001
        return pix.tobytes("png")


def _raw_rects(page) -> list:
    """收集页面中所有可能是图的矩形：内嵌图片 + 矢量绘图簇。"""
    rects: list[fitz.Rect] = []

    # 1) 内嵌栅格图片的真实包围盒
    for info in page.get_images(full=True):
        xref = info[0]
        try:
            for r in page.get_image_rects(xref):
                if r.width >= 20 and r.height >= 20:
                    rects.append(fitz.Rect(r))
        except Exception:  # noqa: BLE001
            continue

    # 2) 矢量绘图（matplotlib / 示意图）的矩形
    try:
        drawings = page.get_drawings()
    except Exception:  # noqa: BLE001
        drawings = []
    for d in drawings:
        r = d.get("rect")
        if r is None or r.width <= 1 or r.height <= 1:
            continue
        rects.append(fitz.Rect(r))
    return rects


def _merge_rects(rects: list, gap: float) -> list:
    """把相互邻近的矩形并成图区（组图按整体处理，不拆成碎片）。"""
    items = [fitz.Rect(r) for r in rects]
    changed = True
    while changed:
        changed = False
        merged: list = []
        for r in items:
            hit = -1
            for i, m in enumerate(merged):
                grown = fitz.Rect(m)
                grown |= r
                # 相交或间距小于 gap 就合并
                near = (m.x1 + gap >= r.x0 and r.x1 + gap >= m.x0
                        and m.y1 + gap >= r.y0 and r.y1 + gap >= m.y0)
                if near:
                    hit = i
                    merged[i] = grown
                    changed = True
                    break
            if hit < 0:
                merged.append(fitz.Rect(r))
        items = merged
        if len(items) > 400:  # 防病态文档死循环
            break
    return items


def _figures_for_page(doc, page) -> list[dict]:
    """返回该页的图区列表（已按阅读顺序排序，每项含裁剪后的 PNG）。"""
    page_area = page.rect.width * page.rect.height
    rects = _raw_rects(page)
    if not rects:
        return []

    clusters = _merge_rects(rects, MERGE_GAP)

    figs = []
    seen_boxes: list[fitz.Rect] = []
    for c in clusters:
        if c.width < MIN_FIG_W or c.height < MIN_FIG_H:
            continue
        ratio = (c.width * c.height) / page_area
        if ratio < MIN_FIG_AREA_RATIO:
            continue
        if ratio > MAX_FIG_AREA_RATIO:
            continue  # 整页大背景（扫描页/水印），不是插图
        # 过滤横贯整页的细表格线
        if c.width > page.rect.width * 0.96 and c.height < 50:
            continue
        # 去重：与已收图区高度重叠则跳过
        dup = False
        for b in seen_boxes:
            inter = fitz.Rect(b) & c
            if not inter.is_empty:
                ia = inter.width * inter.height
                if ia > 0.75 * c.width * c.height:
                    dup = True
                    break
        if dup:
            continue
        png = _clip_png(page, c, RENDER_DPI)
        if not png:
            continue
        seen_boxes.append(c)
        figs.append({"bytes": png, "rect": c})

    figs.sort(key=lambda f: _reading_key(page, f.get("rect")))
    return figs


def _reading_key(page, rect):
    """按阅读顺序排序：先左栏后右栏，再按纵向位置。"""
    mid = page.rect.width / 2.0
    cx = (rect.x0 + rect.x1) / 2.0 if rect is not None else mid
    col = 0 if cx < mid else 1
    y = rect.y0 if rect is not None else 0
    return (col, round(y, 1))


def _normalize_math(md: str) -> str:
    """统一数学分隔符，并把 \\tag 改成显式编号。

    同时把 pandoc(texmath) 不认识的宏改成等价写法，否则整条公式会退化成
    纯文本（docx 里就不是可编辑公式了）：
      \\argmin -> \\arg\\min, \\argmax -> \\arg\\max
      \\boldsymbol/\\bm -> \\mathbf
      \\operatorname*{X} -> \\mathrm{X}
    """
    # \[ ... \] -> $$ ... $$
    md = re.sub(r"\\\[(.*?)\\\]", lambda m: "$$" + m.group(1).strip() + "$$", md, flags=re.S)
    # \( ... \) -> $ ... $
    md = re.sub(r"\\\((.*?)\\\)", lambda m: "$" + m.group(1).strip() + "$", md, flags=re.S)
    # \begin{equation}...\end{equation} -> $$ ... $$
    md = re.sub(r"\\begin\{equation\*?\}(.*?)\\end\{equation\*?\}",
                lambda m: "$$" + m.group(1).strip() + "$$", md, flags=re.S)
    # \tag{N} -> \qquad (N)
    md = re.sub(r"\\tag\*?\{([^}]*)\}", lambda m: "\\qquad (%s)" % m.group(1).strip(), md)

    # 宏兼容：texmath 不支持的写法
    md = re.sub(r"\\argmin(?![a-zA-Z])", r"\\arg\\min", md)
    md = re.sub(r"\\argmax(?![a-zA-Z])", r"\\arg\\max", md)
    md = re.sub(r"\\operatorname\*?\{([^{}]*)\}", r"\\mathrm{\1}", md)
    md = re.sub(r"\\boldsymbol(?![a-zA-Z])", r"\\mathbf", md)
    md = re.sub(r"\\bm(?![a-zA-Z])", r"\\mathbf", md)
    # \mathop{...} / \limits 之类 texmath 常见不支持项，稳妥降级
    md = re.sub(r"\\mathop\{([^{}]*)\}", r"\\mathrm{\1}", md)
    md = md.replace("\\limits", "")
    md = md.replace("\\nolimits", "")
    return md


def _strip_fences(md: str) -> str:
    """模型偶尔把整段包进 ```markdown ... ```，去掉外层围栏。"""
    s = md.strip()
    m = re.match(r"^```[a-zA-Z]*\s*\n(.*)\n```$", s, flags=re.S)
    if m:
        return m.group(1).strip()
    return s


def _substitute_figures(md: str, figs: list[dict]) -> str:
    """把 [[FIGURE:k]] 替换成内嵌图片，未用到的图追加到末尾。

    图片必须单独成段：前后各留一个空行，否则 pandoc 会把图注并进同一段，
    导致该段不是"纯图片段落"，docx 里就套不到居中的图片样式。
    """
    used = set()

    def repl(m):
        k = int(m.group(1))
        if 1 <= k <= len(figs):
            used.add(k)
            return "\n\n![](%s)\n\n" % _img_data_uri(figs[k - 1]["bytes"])
        return ""

    md = re.sub(r"[ \t]*\[\[FIGURE:(\d+)\]\][ \t]*", repl, md)
    # 折叠可能出现的多余空行
    md = re.sub(r"\n{3,}", "\n\n", md)

    leftovers = [i for i in range(1, len(figs) + 1) if i not in used]
    if leftovers:
        imgs = "\n\n".join("![](%s)" % _img_data_uri(figs[i - 1]["bytes"]) for i in leftovers)
        md = md.rstrip() + "\n\n" + imgs + "\n"
    return md


def _manifest(figs: list[dict], page) -> str:
    if not figs:
        return ""
    lines = ["This page contains %d figure(s); insert a [[FIGURE:k]] line at each figure's location:"
             % len(figs)]
    for i, f in enumerate(figs, 1):
        r = f.get("rect")
        if r is None:
            pos = "unknown position"
        else:
            mid = page.rect.width / 2.0
            cx = (r.x0 + r.x1) / 2.0
            col = "left column" if cx < mid else "right column"
            third = page.rect.height / 3.0
            band = "upper" if r.y0 < third else ("middle" if r.y0 < third * 2 else "lower")
            pos = "%s, %s part" % (col, band)
        lines.append("  Figure %d: %s" % (i, pos))
    return "\n".join(lines)


def convert(pdf_bytes: bytes, key: str, dpi: int = RENDER_DPI,
            on_progress=None, workers: int | None = None) -> dict:
    """把整份 PDF 转成 Markdown。

    渲染在调用线程里逐页做（PyMuPDF 的 Document 不是线程安全的），
    只有 DeepSeek 请求走线程池并发——单页 15~20 秒主要是网络与推理，
    并发后总耗时接近「页数 / 并发数」而不是逐页相加。

    on_progress(done, total, stage) 用于前端显示进度。
    返回 {markdown, pages, figures, usage, log, failed}
    """
    if fitz is None:
        raise PdfError("缺少 PyMuPDF，无法解析 PDF")

    if workers is None:
        try:
            workers = int(os.environ.get("PS_PDF_WORKERS", "6"))
        except ValueError:
            workers = 6
    workers = max(1, min(workers, 8))

    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    total = doc.page_count
    n_figs = 0
    tasks: list[tuple] = []
    try:
        # 1) 串行渲染 + 抽图，把所有 heavy 的 PyMuPDF 操作留在主线程
        for idx in range(total):
            page = doc[idx]
            if on_progress:
                on_progress(idx, total, "render")
            png = _render(page, dpi)
            figs = _figures_for_page(doc, page)
            n_figs += len(figs)
            user_text = USER_HINT
            manifest = _manifest(figs, page)
            if manifest:
                user_text += "\n\n" + manifest
            tasks.append((idx, png, figs, user_text))
    finally:
        doc.close()

    if not tasks:
        raise PdfError("PDF 没有可处理的页面")

    # 2) 并发调用视觉接口
    results: dict[int, dict] = {}
    failed: list[tuple[int, str]] = []
    finished = 0
    workers = min(workers, total)

    def _call(user_text: str, png: bytes) -> dict:
        last: Exception | None = None
        for attempt in range(2):
            try:
                return deepseek.chat_vision(
                    key, SYSTEM_PROMPT, user_text, png, detail="high")
            except deepseek.DeepSeekError as e:
                # 鉴权/欠费属于全局错误，重试没有意义，直接抛出
                if e.status in (401, 402, 403):
                    raise
                last = e
                time.sleep(1.5 * (attempt + 1))
        raise last if last else deepseek.DeepSeekError("请求失败")

    with cf.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_call, t[3], t[1]): t[0] for t in tasks}
        for fut in cf.as_completed(futures):
            idx = futures[fut]
            try:
                results[idx] = fut.result()
            except deepseek.DeepSeekError as e:
                if e.status in (401, 402, 403):
                    for f in futures:
                        f.cancel()
                    raise
                failed.append((idx + 1, e.message))
            except Exception as e:  # noqa: BLE001
                failed.append((idx + 1, str(e)))
            finished += 1
            if on_progress:
                on_progress(finished, total, "vision")

    if not results:
        msg = failed[0][1] if failed else "全部页面转换失败"
        raise PdfError(msg)

    # 3) 按页序拼装
    parts: list[str] = []
    usage_in = usage_out = 0
    log: list[str] = []
    by_page = {t[0]: t for t in tasks}
    for idx in range(total):
        res = results.get(idx)
        figs = by_page[idx][2]
        if res is None:
            err = next((m for p, m in failed if p == idx + 1), "未知错误")
            parts.append("> [第 %d 页转换失败：%s]" % (idx + 1, err))
            log.append("[第 %d 页] 失败：%s" % (idx + 1, err))
            continue
        md = _strip_fences(res.get("text", ""))
        md = _normalize_math(md)
        md = _substitute_figures(md, figs)
        if md.strip():
            parts.append(md.strip())
        u = res.get("usage") or {}
        usage_in += int(u.get("prompt_tokens") or 0)
        usage_out += int(u.get("completion_tokens") or 0)
        log.append("[第 %d 页] %d 字符, %d 图, in=%s out=%s" % (
            idx + 1, len(md), len(figs), u.get("prompt_tokens"), u.get("completion_tokens")))

    markdown = "\n\n".join(parts).strip() + "\n"
    return {
        "markdown": markdown,
        "pages": total,
        "figures": n_figs,
        "usage": {"input": usage_in, "output": usage_out},
        "log": "\n".join(log),
        "failed": failed,
        "workers": workers,
    }
