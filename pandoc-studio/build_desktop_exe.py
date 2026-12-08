"""构建桌面版单文件 exe（原生窗口，无浏览器、无黑控制台）。

用法：
    python build_desktop_exe.py            # 完整版（含 PDF → Markdown）
    python build_desktop_exe.py --no-pdf   # 精简版（去掉 PyMuPDF，约省 19MB）

体积优化要点：
1. pandoc.exe 静态链接 GHC 运行时，228MB，但 LZMA 只压到 25MB；
   PyInstaller onefile 的 deflate 只能压到 40MB。所以打包时另存 pandoc.exe.xz，
   首次运行时解压到 %LOCALAPPDATA%\\Pandoc Studio\\runtime（实测 1.1 秒）。
2. PyMuPDF 自带 19 个 ONNX 版面分析模型（约 49MB）和 mupdf-devel 开发库，
   本项目只用到页面渲染，全部剔除。
3. numpy / Pillow 是 PyMuPDF 的可选依赖（走 .to_numpy() / .pil_save()），
   本项目不调用，排除。
"""
from __future__ import annotations

import lzma
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

from engine import tools  # noqa: E402

NAME = "PandocStudio Desktop"
BUILD = os.path.join(ROOT, "build-desktop")

# 这些目录在运行时根本不会被读到
DROP_DATAS = (
    "pymupdf/layout/resources/onnx",
    "pymupdf/layout/onnx",
    "pymupdf/mupdf-devel",
)
DROP_MODULES = [
    "numpy", "PIL", "Pillow",
    "tkinter", "_tkinter", "turtle", "turtledemo",
    "matplotlib", "scipy", "pandas", "IPython", "jupyter",
    "pytest", "pydoc", "doctest",
    "setuptools", "pkg_resources", "pip", "wheel",
]


def make_pandoc_xz(pandoc: str) -> str:
    """把 pandoc 压成 .xz；已存在且不比源文件旧则复用。"""
    os.makedirs(BUILD, exist_ok=True)
    out = os.path.join(BUILD, "pandoc.exe.xz")
    if (os.path.isfile(out) and os.path.getsize(out) > 5 * 1024 * 1024
            and os.path.getmtime(out) >= os.path.getmtime(pandoc)):
        print("复用已缓存的 pandoc.exe.xz（%.1f MB）" % (os.path.getsize(out) / 1048576))
        return out
    print("压缩 pandoc.exe（%.0f MB → LZMA，约 1 分钟）..."
          % (os.path.getsize(pandoc) / 1048576), flush=True)
    tmp = out + ".part"
    with open(pandoc, "rb") as fin, lzma.open(tmp, "wb", preset=6) as fout:
        shutil.copyfileobj(fin, fout, 8 * 1024 * 1024)
    os.replace(tmp, out)
    print("  → %.1f MB" % (os.path.getsize(out) / 1048576))
    return out


def write_spec(xz: str, icon: str, with_pdf: bool) -> str:
    static = os.path.join(ROOT, "static")
    templates = os.path.join(ROOT, "engine", "templates")
    datas = [(static, "static"), (xz, ".")]
    if os.path.isdir(templates):
        datas.append((templates, os.path.join("engine", "templates")))

    hidden = [
        "webview.platforms.edgechromium",
        "webview.platforms.winforms",
        "clr", "pythonnet", "clr_loader",
    ]
    if with_pdf:
        hidden += ["pymupdf", "fitz"]

    excludes = list(DROP_MODULES)
    if not with_pdf:
        excludes += ["pymupdf", "fitz"]

    drop_literal = ",\n    ".join(repr(x) for x in DROP_DATAS)
    hidden_literal = ",\n    ".join(repr(x) for x in hidden)
    excl_literal = ",\n    ".join(repr(x) for x in excludes)
    # datas 用绝对路径，避免 PyInstaller 相对 cwd 解析
    datas_literal = ",\n        ".join("(%r, %r)" % (a, b) for a, b in datas)
    icon_line = "    icon=%r,\n" % icon if os.path.isfile(icon) else ""

    spec = '''# -*- mode: python ; coding: utf-8 -*-
# 由 build_desktop_exe.py 生成，请勿手工修改。

from PyInstaller.utils.hooks import collect_all

DROP_DATAS = (
    %s,
)

_webview_datas, _webview_bins, _webview_hidden = collect_all('webview')

a = Analysis(
    [%r],
    pathex=[%r],
    binaries=_webview_bins,
    datas=[
        %s,
    ] + _webview_datas,
    hiddenimports=list((%s)) + _webview_hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=(%s),
    noarchive=False,
    optimize=0,
)

def _keep(dest):
    p = dest.replace('\\\\', '/').lower()
    return not any(k in p for k in DROP_DATAS)

# PyMuPDF 的 ONNX 版面分析模型 / 开发库体积大，且渲染路径上用不到
a.datas = [d for d in a.datas if _keep(d[0])]
a.binaries = [t for t in a.binaries if _keep(t[0])]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name=%r,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
%s)
''' % (
        drop_literal,
        os.path.join(ROOT, "desktop.py"),
        ROOT,
        datas_literal,
        hidden_literal,
        excl_literal,
        NAME,
        icon_line,
    )
    path = os.path.join(BUILD, NAME + ".spec")
    with open(path, "w", encoding="utf-8") as f:
        f.write(spec)
    return path


def main() -> int:
    with_pdf = "--no-pdf" not in sys.argv
    pandoc = tools.which_pandoc()
    if not pandoc or not os.path.isfile(pandoc):
        print("未找到 pandoc，请把 pandoc.exe 放到 Pandoc 目录或 PATH 中。")
        return 1
    if not os.path.isdir(os.path.join(ROOT, "static")):
        print("缺少 static 目录。")
        return 1

    if not with_pdf:
        print("模式：精简版（不含 PDF → Markdown）")

    xz = make_pandoc_xz(pandoc)
    spec = write_spec(xz, os.path.join(ROOT, "app.ico"), with_pdf)

    print("打包（剔除 ONNX 模型 / numpy / Pillow ...）...", flush=True)
    code = subprocess.call(
        [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
         "--distpath", os.path.join(ROOT, "dist"), "--workpath", BUILD, spec],
        cwd=ROOT,
    )
    exe = os.path.join(ROOT, "dist", NAME + ".exe")
    if code == 0 and os.path.isfile(exe):
        print("\n完成：%s（%.1f MB）" % (exe, os.path.getsize(exe) / 1048576.0))
        print("双击即可打开独立软件窗口；首次启动会解压 pandoc（约 5 秒），之后约 2 秒。")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
