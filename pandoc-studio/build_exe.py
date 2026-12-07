"""构建可分发给别人的 Windows 单文件 exe。

用法：python build_exe.py
产物：dist/PandocStudio.exe
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

from engine import tools  # noqa: E402


def main() -> int:
    pandoc = tools.which_pandoc()
    if not pandoc or not os.path.isfile(pandoc):
        print("未找到 pandoc，请把 pandoc.exe 放到 Pandoc 目录或 PATH 中。")
        return 1

    static = os.path.join(ROOT, "static")
    templates = os.path.join(ROOT, "engine", "templates")
    if not os.path.isdir(static):
        print("缺少 static 目录。")
        return 1

    args = [
        "-m", "PyInstaller",
        "--onefile",
        "--console",
        "--clean",
        "--noconfirm",
        "--name", "PandocStudio",
        "--distpath", os.path.join(ROOT, "dist"),
        "--workpath", os.path.join(ROOT, "build"),
        "--specpath", os.path.join(ROOT, "build"),
        "--add-binary", "%s%sbin" % (pandoc, os.pathsep),
        "--add-data", "%s%sstatic" % (static, os.pathsep),
    ]
    if os.path.isdir(templates):
        args += ["--add-data", "%s%sengine/templates" % (templates, os.pathsep)]

    # PDF -> Markdown 依赖 PyMuPDF（含原生扩展，必须整包收集）
    try:
        import pymupdf  # noqa: F401
        args += ["--hidden-import", "pymupdf", "--hidden-import", "fitz"]
    except Exception:  # noqa: BLE001
        print("提示：未安装 PyMuPDF，打包后 PDF 功能将不可用（pip install pymupdf）")

    args.append(os.path.join(ROOT, "server.py"))

    print("打包中，内置 pandoc：%s" % pandoc)
    code = subprocess.call([sys.executable] + args, cwd=ROOT)
    exe = os.path.join(ROOT, "dist", "PandocStudio.exe")
    if code == 0 and os.path.isfile(exe):
        print("\n完成：%s（%.1f MB）" % (exe, os.path.getsize(exe) / 1048576.0))
        print("可直接把这一个 exe 发给别人使用。")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
