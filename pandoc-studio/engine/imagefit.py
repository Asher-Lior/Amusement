"""图片自适应排版。

目标：图片超过页面可用宽度时自动缩小到设定比例，小图保持原始尺寸不被放大，
Markdown 中已经写了 {width=...} / {height=...} 的图片完全尊重用户指定。

实现方式：在 pandoc 读取 markdown 之前，扫描图片引用，读取图片真实像素尺寸
（不依赖外部库，直接解析图片文件头），判断自然宽度是否超过页面可用宽度，
只对超宽图注入 width=<max>% 属性。之后各 writer（docx/latex/html/pptx/epub）
都会按 pandoc 标准语义处理这个属性，效果一致。
"""
from __future__ import annotations

import os
import re
import struct

from .opts import column_width_mm

# pandoc 对无 DPI 信息的图片按 72 DPI 换算物理尺寸（与 writer 实际渲染一致）
DEFAULT_DPI = 72.0
MM_PER_INCH = 25.4

# 匹配 ![alt](src "title"){attrs}，兼容 <含空格路径> 和可选属性块
_IMG_RE = re.compile(
    r'(!\[[^\]]*\]\(\s*)(<[^>]+>|[^\s)]+)(\s+"[^"]*")?(\s*\))(\{[^{}]*\})?'
)
_HAS_SIZE_RE = re.compile(r'\b(width|height)\s*=', re.I)
_SKIP_PREFIX = ("data:", "http:", "https:", "mailto:", "file:")


def rewrite_images(text: str, fn) -> str:
    """对每个图片引用调用 fn(match)，用于改路径、换图源等。"""
    return _IMG_RE.sub(fn, str(text or ""))


def _image_size(path: str) -> tuple[int, int] | None:
    """读取 PNG / JPEG / GIF / BMP / WebP 的像素尺寸，失败返回 None。"""
    try:
        with open(path, "rb") as f:
            head = f.read(32)
            if len(head) < 8:
                return None
            # PNG
            if head[:8] == b"\x89PNG\r\n\x1a\n":
                if len(head) >= 24:
                    return struct.unpack(">II", head[16:24])
                return None
            # GIF
            if head[:6] in (b"GIF87a", b"GIF89a"):
                return struct.unpack("<HH", head[6:10])
            # BMP
            if head[:2] == b"BM" and len(head) >= 26:
                return struct.unpack("<ii", head[18:26])
            # JPEG：顺序扫描 marker，找 SOF（C0-C3, C5-C7, C9-CB, CD-CF）
            if head[:2] == b"\xff\xd8":
                f.seek(2)
                while True:
                    b = f.read(1)
                    if not b:
                        return None
                    if b != b"\xff":
                        continue
                    marker = f.read(1)
                    while marker == b"\xff":
                        marker = f.read(1)
                    if not marker:
                        return None
                    m = marker[0]
                    if m in (0xD8, 0xD9) or 0xD0 <= m <= 0xD7:
                        continue
                    seglen_data = f.read(2)
                    if len(seglen_data) < 2:
                        return None
                    seglen = struct.unpack(">H", seglen_data)[0]
                    if m in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                             0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                        data = f.read(5)
                        if len(data) < 5:
                            return None
                        h, w = struct.unpack(">HH", data[1:5])
                        return w, h
                    f.seek(seglen - 2, 1)
            # WebP：RIFF....WEBP
            if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
                chunk = head[12:16]
                if chunk == b"VP8X":
                    data = f.read(10)
                    if len(data) >= 10:
                        w = int.from_bytes(data[4:7], "little") + 1
                        h = int.from_bytes(data[7:10], "little") + 1
                        return w, h
                if chunk == b"VP8 ":
                    data = f.read(10)
                    if len(data) >= 10:
                        w = struct.unpack("<H", data[6:8])[0] & 0x3FFF
                        h = struct.unpack("<H", data[8:10])[0] & 0x3FFF
                        return w, h
                if chunk == b"VP8L":
                    data = f.read(9)
                    if len(data) >= 5:
                        bits = int.from_bytes(data[1:5], "little")
                        w = (bits & 0x3FFF) + 1
                        h = ((bits >> 14) & 0x3FFF) + 1
                        return w, h
    except (OSError, ValueError, struct.error):
        return None
    return None


def _resolve(src: str, source_dir: str, workdir: str) -> str | None:
    """在图片来源目录及工作目录中定位图片文件。"""
    if not src or src.lower().startswith(_SKIP_PREFIX):
        return None
    candidates: list[str] = []
    if os.path.isabs(src):
        candidates.append(src)
    else:
        for base in (source_dir, workdir):
            if base:
                candidates.append(os.path.join(base, src))
    for c in candidates:
        try:
            if os.path.isfile(c):
                return c
        except OSError:
            continue
    return None


def autofit_markdown(md_text: str, o: dict, source_dir: str = "",
                     workdir: str = "") -> str:
    """按页面可用宽度对超宽图片注入 width 属性。

    o["image"] 需包含 auto（是否启用）与 max_width（百分比 20~100）。
    已经指定 width/height 的图片、无法读取尺寸的图片一律原样保留。
    """
    img = o.get("image") or {}
    if not img.get("auto", True):
        return md_text
    if not md_text or "![" not in md_text:
        return md_text

    # 双栏时图片只能占一栏宽度，不能按整页宽度计算，否则会溢出栏外。
    avail = column_width_mm(o)
    pct = max(20, min(100, int(round(float(img.get("max_width", 100))))))
    allow_mm = avail * pct / 100.0

    def repl(m: re.Match) -> str:
        prefix, src, title, close, attrs = m.groups()
        if attrs and _HAS_SIZE_RE.search(attrs):
            return m.group(0)  # 用户已指定尺寸
        raw = src[1:-1] if src.startswith("<") and src.endswith(">") else src
        path = _resolve(raw, source_dir, workdir)
        if not path:
            return m.group(0)  # 找不到图片（data URI / 网络图 / 缺失）原样保留
        size = _image_size(path)
        if not size or size[0] <= 0:
            return m.group(0)
        natural_mm = size[0] / DEFAULT_DPI * MM_PER_INCH
        if natural_mm <= allow_mm + 0.5:
            return m.group(0)  # 小图：保持原始尺寸，不放大

        new_width = "width=%d%%" % pct
        if attrs:
            inner = attrs[1:-1].strip()
            new_attrs = "{%s %s}" % (inner, new_width) if inner else "{%s}" % new_width
        else:
            new_attrs = "{%s}" % new_width
        return prefix + src + (title or "") + close + new_attrs

    return _IMG_RE.sub(repl, md_text)
