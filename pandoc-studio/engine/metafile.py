"""把 Word 里的 WMF / EMF 矢量图转成 PNG。

pandoc 自己不做栅格化：它在 --extract-media 时只是把 image1.wmf 原样拷出来，
到写 PDF 时才去量图片尺寸，量不出来就 `Cannot determine size of graphic ...
(no BoundingBox)`，整篇导出直接失败。docx / LaTeX 也都不认这种格式。

Windows 自带的 GDI+ 能渲染 Metafile，所以用 PowerShell + System.Drawing 转一份
PNG 放在原图旁边，再把 Markdown 里的引用改过去。不引入 ImageMagick / Pillow 依赖。

非 Windows 或者 PowerShell 不可用时返回原文，不阻断转换。
"""
from __future__ import annotations

import base64
import gzip
import json
import os
import re
import tempfile

# 只有这些扩展名需要栅格化
METAFILE_EXT = (".wmf", ".emf", ".wmz", ".emz")

_IMG_RE = re.compile(
    r'(!\[[^\]]*\]\(\s*)(<[^>]+>|[^\s)]+)(\s+"[^"]*")?(\s*\))(\{[^{}]*\})?'
)
_SKIP_PREFIX = ("data:", "http:", "https:", "mailto:", "file:", "#")

# 同一个文件转换失败过就不再重试，避免预览每敲一个字就拉一次 PowerShell
_FAILED: set[tuple[str, float]] = set()

_PS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
$jobs = Get-Content -LiteralPath '__JOBS__' -Raw -Encoding UTF8 | ConvertFrom-Json
foreach ($j in $jobs) {
  try {
    $img = [System.Drawing.Image]::FromFile($j.src)
    $w = [int]$img.Width
    $h = [int]$img.Height
    if ($w -le 0 -or $h -le 0) { throw 'zero size' }
    $scale = 2
    if ($w * $scale -gt 2600) { $scale = [int][Math]::Floor(2600 / $w); if ($scale -lt 1) { $scale = 1 } }
    $nw = [int]($w * $scale)
    $nh = [int]($h * $scale)
    $bmp = New-Object -TypeName System.Drawing.Bitmap -ArgumentList $nw, $nh
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.Clear([System.Drawing.Color]::White)
    $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
    $g.DrawImage($img, 0, 0, $nw, $nh)
    $bmp.Save($j.dst, [System.Drawing.Imaging.ImageFormat]::Png)
    $g.Dispose()
    $bmp.Dispose()
    $img.Dispose()
    Write-Output ("OK`t" + $j.src)
  } catch {
    Write-Output ("FAIL`t" + $j.src + "`t" + $_.Exception.Message)
  }
}
"""


def is_metafile(path: str) -> bool:
    return os.path.splitext(str(path or ""))[1].lower() in METAFILE_EXT


def has_metafile_ref(text: str) -> bool:
    low = str(text or "").lower()
    return any(ext + ")" in low or ext + ">" in low or ext + " " in low or ext + "}" in low
               for ext in METAFILE_EXT)


def _ps_quote(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def _ps_run(script: str) -> str:
    """整段脚本 base64(UTF-16LE) 传 -EncodedCommand：中文路径不会在命令行上被截断。"""
    from . import tools

    payload = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    cmd = ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
           "-EncodedCommand", payload]
    rc, out, err = tools.run_capture_text(cmd, timeout=120, env=tools.subprocess_env())
    if rc != 0 and not out.strip():
        return ""
    return out


def _unpack(source: str, workdir: str) -> str:
    """wmz / emz 是 gzip 过的 wmf / emf，先解出来。"""
    ext = os.path.splitext(source)[1].lower()
    if ext not in (".wmz", ".emz"):
        return source
    inner = os.path.join(workdir, os.path.splitext(os.path.basename(source))[0]
                         + (".wmf" if ext == ".wmz" else ".emf"))
    if os.path.isfile(inner):
        return inner
    try:
        with gzip.open(source, "rb") as src, open(inner, "wb") as dst:
            dst.write(src.read())
        return inner
    except OSError:
        return source


def convert(paths: list[str], workdir: str | None = None) -> dict[str, str]:
    """批量转成 PNG，返回 {原文件绝对路径: PNG 绝对路径}。失败的不进字典。"""
    if os.name != "nt" or not paths:
        return {}

    todo: list[tuple[str, str, str]] = []   # (原路径, 实际参与转换的路径, 目标 png)
    for raw in paths:
        src = os.path.abspath(raw)
        if not os.path.isfile(src):
            continue
        png = os.path.splitext(src)[0] + ".png"
        if os.path.isfile(png) and os.path.getsize(png) > 0:
            continue
        try:
            stamp = os.path.getmtime(src)
        except OSError:
            continue
        if (src, stamp) in _FAILED:
            continue
        todo.append((src, _unpack(src, workdir or os.path.dirname(src)), png))

    if not todo:
        return {os.path.abspath(raw): os.path.splitext(os.path.abspath(raw))[0] + ".png"
                for raw in paths
                if os.path.isfile(os.path.splitext(os.path.abspath(raw))[0] + ".png")}

    jobs = [{"src": real, "dst": png} for _src, real, png in todo]
    fd, jpath = tempfile.mkstemp(prefix="ps-wmf-", suffix=".json")
    os.close(fd)
    try:
        with open(jpath, "w", encoding="utf-8") as f:
            json.dump(jobs, f, ensure_ascii=False)
        out = _ps_run(_PS_SCRIPT.replace("__JOBS__", jpath.replace("'", "''")))
    finally:
        try:
            os.remove(jpath)
        except OSError:
            pass

    by_real = {os.path.abspath(real): (src, png) for src, real, png in todo}
    done: dict[str, str] = {}
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) < 2:
            continue
        src, png = by_real.get(os.path.abspath(parts[1]), ("", ""))
        if not src:
            continue
        if parts[0] == "OK" or os.path.isfile(png):
            done[src] = png
        elif parts[0] == "FAIL":
            try:
                _FAILED.add((src, os.path.getmtime(src)))
            except OSError:
                pass

    # 兜底：脚本没回话但文件确实生成了，也算成功
    for src, _real, png in todo:
        if os.path.isfile(png) and os.path.getsize(png) > 0:
            done.setdefault(src, png)
    return done


def fix_markdown(text: str, base_dirs: list[str], drop_missing: bool = False) -> tuple[str, list[str]]:
    """把 Markdown 里的 wmf / emf 引用换成 PNG。

    返回 (新文本, 转换失败且被丢掉的图片说明)。drop_missing=True 时
    （PDF / LaTeX 目标）转不出来的图会退化成占位文字，否则整篇会导出失败。
    """
    text = str(text or "")
    if not text or not has_metafile_ref(text):
        return text, []

    wanted: list[str] = []
    for m in _IMG_RE.finditer(text):
        raw = m.group(2).strip().strip("<>")
        if not raw or raw.lower().startswith(_SKIP_PREFIX):
            continue
        if not is_metafile(os.path.basename(raw.split("?")[0].split("#")[0])):
            continue
        for d in base_dirs:
            if not d:
                continue
            cand = raw if os.path.isabs(raw) else os.path.join(d, raw.replace("/", os.sep))
            if os.path.isfile(cand):
                wanted.append(os.path.abspath(cand))
                break

    mapping = convert(wanted) if wanted else {}
    dropped: list[str] = []

    def repl(m):
        head, raw_group, tail_space, tail, attrs = m.group(1), m.group(2), m.group(3), m.group(4), m.group(5)
        raw = raw_group.strip().strip("<>")
        base = os.path.basename(raw.split("?")[0].split("#")[0])
        if not base or not is_metafile(base) or raw.lower().startswith(_SKIP_PREFIX):
            return m.group(0)
        hit = ""
        for d in base_dirs:
            if not d:
                continue
            cand = raw if os.path.isabs(raw) else os.path.join(d, raw.replace("/", os.sep))
            if os.path.isfile(cand):
                hit = os.path.abspath(cand)
                break
        png = mapping.get(hit) if hit else None
        if png:
            new_ref = (os.path.splitext(raw)[0] + ".png") if not os.path.isabs(raw) else png
            return head + new_ref + (tail_space or "") + tail + (attrs or "")
        if drop_missing:
            alt = re.search(r'!\[([^\]]*)\]', m.group(0))
            label = (alt.group(1).strip() if alt else "") or "图片"
            dropped.append(base)
            return "*［%s：原图是 WMF 矢量图，无法转换］*" % label
        return m.group(0)

    new_text = _IMG_RE.sub(repl, text)
    return new_text, dropped
