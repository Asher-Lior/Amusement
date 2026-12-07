"""字体探测与回退：枚举本机真实字体名，并在字体缺失时选择同族替代。

设计要点：
- Windows 用 GDI 枚举字体族，拿到的就是 fontspec / Word / CSS 真正认得的名字；
  不依赖 C:\\Windows\\Fonts 的文件名白名单。
- 同时扫描系统字体目录与用户字体目录，覆盖用户自己装的字体。
- 每个字体族维护一组别名（中文名 /英文名 / 思源等），任一别名存在即可命中；
  配置里残留的无效字体名会被映射到本机实际存在的别名，避免导出时报错。
"""
from __future__ import annotations

import ctypes
import os
import re
from functools import lru_cache

# GB2312_CHARSET：用它可以筛出真正支持中文的字体族
_CJK_CHARSET = 134
_DEFAULT_CHARSET = 0

# 每组按「优先显示名」排在前面；同一组内的名字互为别名
FONT_GROUPS = {
    "cjk": [
        ["宋体", "SimSun", "SimSun-ExtB", "Noto Serif CJK SC", "Noto Serif SC",
         "Source Han Serif SC", "思源宋体", "STSong", "华文宋体", "Songti SC"],
        ["黑体", "SimHei", "Noto Sans CJK SC", "Noto Sans SC", "Source Han Sans SC",
         "思源黑体", "STHeiti", "华文黑体", "Heiti SC"],
        ["微软雅黑", "Microsoft YaHei", "MSYH"],
        ["楷体", "KaiTi", "STKaiti", "华文楷体", "Kaiti SC"],
        ["仿宋", "FangSong", "STFangsong", "华文仿宋", "FangSong GB2312"],
        ["等线", "DengXian", "Deng"],
        ["苹方", "PingFang SC", "PingFang"],
        ["鸿蒙字体", "HarmonyOS Sans SC", "HarmonyOS Sans"],
        ["方正书宋", "FZShuSong-Z01S", "FZSSJW"],
    ],
    "latin": [
        ["Times New Roman", "Times", "Liberation Serif", "Nimbus Roman"],
        ["Arial", "Arial Unicode MS", "Liberation Sans", "Helvetica", "Nimbus Sans"],
        ["Calibri", "Carlito"],
        ["Cambria", "Caladea"],
        ["Georgia"],
        ["Garamond", "EB Garamond"],
        ["Consolas", "Liberation Mono", "DejaVu Sans Mono", "Menlo", "Monaco", "Courier New", "Courier"],
        ["Segoe UI", "Segoe", "Selawik"],
        ["Verdana"],
        ["Tahoma"],
        ["Book Antiqua", "Palatino Linotype", "Palatino"],
        ["Noto Sans", "DejaVu Sans", "Noto Serif", "DejaVu Serif"],
    ],
}

# 文件名 → 字体族名，仅作为 GDI 不可用时的兜底
_FILE_ALIASES = {
    "simsun": "宋体", "simhei": "黑体", "msyh": "微软雅黑", "simkai": "楷体",
    "simfang": "仿宋", "deng": "等线", "stsong": "华文宋体", "fzssjw": "方正书宋",
    "times": "Times New Roman", "arial": "Arial", "calibri": "Calibri",
    "cambria": "Cambria", "georgia": "Georgia", "gara": "Garamond",
    "consola": "Consolas", "cour": "Courier New", "segoeui": "Segoe UI",
    "verdana": "Verdana", "tahoma": "Tahoma", "bkant": "Book Antiqua",
}

_FALLBACK = {
    "cjk": ["宋体", "黑体", "微软雅黑"],
    "latin": ["Times New Roman", "Arial", "Calibri"],
}


class _LOGFONTW(ctypes.Structure):
    _fields_ = [
        ("lfHeight", ctypes.c_long),
        ("lfWidth", ctypes.c_long),
        ("lfEscapement", ctypes.c_long),
        ("lfOrientation", ctypes.c_long),
        ("lfWeight", ctypes.c_long),
        ("lfItalic", ctypes.c_byte),
        ("lfUnderline", ctypes.c_byte),
        ("lfStrikeOut", ctypes.c_byte),
        ("lfCharSet", ctypes.c_byte),
        ("lfOutPrecision", ctypes.c_byte),
        ("lfClipPrecision", ctypes.c_byte),
        ("lfQuality", ctypes.c_byte),
        ("lfPitchAndFamily", ctypes.c_byte),
        ("lfFaceName", ctypes.c_wchar * 32),
    ]


def _gdi_families(charset: int) -> set[str]:
    """通过 Windows GDI 枚举字体族名；非 Windows 或无界面环境返回空集合。"""
    if os.name != "nt":
        return set()
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        hdc = user32.GetDC(None)
        if not hdc:
            return set()
        out: set[str] = set()
        proto = ctypes.WINFUNCTYPE(
            ctypes.c_int, ctypes.POINTER(_LOGFONTW), ctypes.c_void_p,
            ctypes.c_ulong, ctypes.c_ssize_t,
        )

        def collect(logfont, _metric, _ftype, _param):
            try:
                name = logfont.contents.lfFaceName.strip()
                if name and not name.startswith("@"):
                    out.add(name)
            except Exception:
                pass
            return 1

        cb = proto(collect)
        lf = _LOGFONTW()
        lf.lfCharSet = charset
        try:
            gdi32.EnumFontFamiliesExW(hdc, ctypes.byref(lf), cb, 0, 0)
        finally:
            user32.ReleaseDC(None, hdc)
        return out
    except Exception:
        return set()


def _font_dirs() -> list[str]:
    dirs = [os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        dirs.append(os.path.join(local, "Microsoft", "Windows", "Fonts"))
    home = os.path.expanduser("~")
    dirs.extend([os.path.join(home, ".fonts"), os.path.join(home, "Library", "Fonts")])
    return [d for d in dirs if os.path.isdir(d)]


def _file_families() -> set[str]:
    names: set[str] = set()
    for d in _font_dirs():
        try:
            files = os.listdir(d)
        except OSError:
            continue
        for fn in files:
            stem, ext = os.path.splitext(fn)
            if ext.lower() not in (".ttf", ".ttc", ".otf", ".fon"):
                continue
            key = re.sub(r"[^a-z0-9]", "", stem.lower())
            if key in _FILE_ALIASES:
                names.add(_FILE_ALIASES[key])
            else:
                clean = re.sub(r"[-_]+", " ", stem).strip()
                clean = re.sub(r"\s+(Regular|Bold|Italic|BoldItalic|VF)$", "", clean, flags=re.I)
                if clean:
                    names.add(clean)
    return names


@lru_cache(maxsize=1)
def installed() -> dict:
    """返回 {'cjk': [...], 'latin': [...], 'map': {别名小写: 可用字体名}}。"""
    all_families = _gdi_families(_DEFAULT_CHARSET) | _file_families()
    cjk_families = _gdi_families(_CJK_CHARSET)

    # GDI 枚举不到中文族名时，用别名表反推（文件名兜底已经写入中文名）
    for group in FONT_GROUPS["cjk"]:
        if any(_key(a) in {_key(x) for x in all_families} for a in group):
            cjk_families.update(a for a in group if _key(a) in {_key(x) for x in all_families})

    alias_map: dict[str, str] = {}
    pools: dict[str, list[str]] = {"cjk": [], "latin": []}
    indexed = {_key(x) for x in all_families}

    # 所有枚举到的字体都进映射表，这样配置里哪怕写着冷门字体也能被正确保留
    for name in all_families:
        alias_map.setdefault(_key(name), name)

    # 下拉框只展示别名表命中的「常用字体」，避免几百项把界面撑爆
    for category, groups in FONT_GROUPS.items():
        for group in groups:
            hits = [a for a in group if _key(a) in indexed]
            if not hits:
                continue
            display = hits[0]
            if display not in pools[category]:
                pools[category].append(display)
            for alias in group:
                alias_map[_key(alias)] = display

    # 名字本身是中文的字体（霞鹜文楷、华文中宋等）也加进中文字体列表
    for name in sorted(all_families, key=str.lower):
        if _looks_cjk(name) and name not in pools["cjk"]:
            pools["cjk"].append(name)

    for category in ("cjk", "latin"):
        if not pools[category]:
            pools[category] = list(_FALLBACK[category])
            for alias in pools[category]:
                alias_map.setdefault(_key(alias), alias)

    # 中文字体同样能显示西文，合并进西文字库，避免西文下拉框过窄
    for name in pools["cjk"]:
        if name not in pools["latin"]:
            pools["latin"].append(name)

    return {"cjk": pools["cjk"], "latin": pools["latin"], "map": alias_map}


def _key(name: str) -> str:
    return re.sub(r"[\s\-_]+", "", str(name or "")).lower()


def _looks_cjk(name: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in str(name))


def resolve(name: str, category: str, fonts: dict | None = None) -> str:
    """把字体名解析为本机实际可用的名字；空值保持空（表示跟随正文）。"""
    raw = str(name or "").strip()
    if not raw:
        return ""
    fonts = fonts or installed()
    mapped = fonts.get("map", {}).get(_key(raw))
    if mapped:
        return mapped
    pool = fonts.get(category) or []
    for candidate in pool:
        if _key(candidate) == _key(raw):
            return candidate
    return pool[0] if pool else ""


def resolve_options(options: dict, fonts: dict | None = None) -> dict:
    """就地修正一份参数里的所有字体字段，返回同一对象。"""
    fonts = fonts or installed()
    body = options.get("body")
    if isinstance(body, dict):
        body["font_cjk"] = resolve(body.get("font_cjk"), "cjk", fonts)
        body["font_latin"] = resolve(body.get("font_latin"), "latin", fonts)
    code = options.get("code")
    if isinstance(code, dict):
        code["font"] = resolve(code.get("font"), "latin", fonts)
    for key in ("title_block",):
        blk = options.get(key)
        if isinstance(blk, dict):
            blk["font_cjk"] = resolve(blk.get("font_cjk"), "cjk", fonts)
            blk["font_latin"] = resolve(blk.get("font_latin"), "latin", fonts)
    headings = options.get("headings")
    if isinstance(headings, dict):
        for h in headings.values():
            if isinstance(h, dict):
                h["font_cjk"] = resolve(h.get("font_cjk"), "cjk", fonts)
                h["font_latin"] = resolve(h.get("font_latin"), "latin", fonts)
    return options
