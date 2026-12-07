"""外部工具探测：pandoc / TeX 往往不在精简的 PATH 里。"""
from __future__ import annotations

import glob
import os
import shutil
import subprocess
import sys
import tempfile
import threading

from . import paths

# 所有外部进程串行执行。
# 多线程 HTTP 服务里并发起 pandoc 会互相踩：Windows 下句柄继承存在竞态，
# 表现是子进程直接以非 0 退出、stdout/stderr 全空（例如 rc=5 但没有任何报错）。
# 排版本来就是单用户 CPU 密集任务，串行反而更稳，也不会互相覆盖预览工作目录。
PROC_LOCK = threading.RLock()


def subprocess_kwargs(extra: dict | None = None) -> dict:
    """给所有外部进程调用附加统一参数。

    打包成 --windowed（无控制台）后，Python 主进程没有控制台；此时若直接
    启动 pandoc / msedge / xelatex，Windows 会为每个子进程临时弹出一个黑色
    终端窗口，点一次按钮闪一次。用 CREATE_NO_WINDOW + STARTUPINFO 彻底抑制。
    """
    kw: dict = {}
    # 注意：不要在 kwargs 里放 stdin —— 调用点大多已经显式传了，
    # 重复关键字会直接 TypeError。缺的那些在调用处单独补。
    if sys.platform == "win32" and getattr(sys, "frozen", False):
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        kw["creationflags"] = flags
        kw["startupinfo"] = subprocess.STARTUPINFO(
            dwFlags=subprocess.STARTF_USESHOWWINDOW,
            wShowWindow=0,  # SW_HIDE
        )
    if extra:
        kw.update(extra)
    return kw


_PANDOC_CACHE: str | None = None
_UNPACK_LOCK = threading.RLock()
# pandoc.exe 静态链接了整套 GHC 运行时，未压缩 228 MB，但 LZMA 只 25 MB。
# onefile 的 deflate 只能压到 40 MB，所以打包时另存为 .xz，首次运行解压到用户
# 目录（实测 1.1 秒），之后直接用缓存，不再反复解压。
_PANDOC_XZ = "pandoc.exe.xz"
_PANDOC_MIN_SIZE = 10 * 1024 * 1024


def _unpack_pandoc() -> str | None:
    """把随包发布的 pandoc.exe.xz 解压到用户目录，返回 exe 路径。"""
    src = paths.resource(_PANDOC_XZ)
    if not os.path.isfile(src):
        return None
    target_dir = paths.user_dir("runtime")
    exe = os.path.join(target_dir, "pandoc.exe")
    with _UNPACK_LOCK:
        if os.path.isfile(exe):
            try:
                if os.path.getsize(exe) >= _PANDOC_MIN_SIZE:
                    return exe
            except OSError:
                pass
        tmp = exe + ".part"
        try:
            import lzma
            with lzma.open(src, "rb") as fin, open(tmp, "wb") as fout:
                shutil.copyfileobj(fin, fout, 4 * 1024 * 1024)
            if os.path.getsize(tmp) < _PANDOC_MIN_SIZE:
                raise OSError("解压结果不完整")
            os.replace(tmp, exe)
        except Exception:  # noqa: BLE001
            try:
                os.remove(tmp)
            except OSError:
                pass
            return None
    return exe


def which_pandoc() -> str | None:
    global _PANDOC_CACHE
    if _PANDOC_CACHE and os.path.isfile(_PANDOC_CACHE):
        return _PANDOC_CACHE
    if paths.FROZEN:
        # 兼容旧包：直接内嵌的 bin/pandoc.exe
        for name in ("pandoc.exe", "pandoc"):
            bundled = paths.resource("bin", name)
            if os.path.isfile(bundled):
                _PANDOC_CACHE = bundled
                return bundled
        unpacked = _unpack_pandoc()
        if unpacked:
            _PANDOC_CACHE = unpacked
            return unpacked
    found = shutil.which("pandoc")
    if found:
        _PANDOC_CACHE = found
        return found
    candidates = [
        os.path.expandvars(r"%LOCALAPPDATA%\Pandoc\pandoc.exe"),
        os.path.expandvars(r"%APPDATA%\local\Pandoc\pandoc.exe"),
        os.path.expandvars(r"%ProgramFiles%\Pandoc\pandoc.exe"),
        os.path.expandvars(r"%ProgramFiles(x86)%\Pandoc\pandoc.exe"),
        "/usr/local/bin/pandoc",
        "/opt/homebrew/bin/pandoc",
        "/usr/bin/pandoc",
    ]
    for c in candidates:
        if c and os.path.isfile(c):
            _PANDOC_CACHE = c
            return c
    return None


def tool_dirs() -> list[str]:
    dirs: list[str] = []
    pd = which_pandoc()
    if pd:
        dirs.append(os.path.dirname(pd))
    patterns = [
        r"C:\texlive\*\bin\windows",
        r"C:\texlive\*\bin\win64",
        r"C:\Program Files\MiKTeX\miktex\bin\x64",
        "/Library/TeX/texbin",
        "/usr/local/texlive/*/bin/*",
    ]
    for pat in patterns:
        dirs.extend(glob.glob(pat))
    clean = [os.path.normpath(d) for d in dirs]
    return [d for d in dict.fromkeys(clean) if os.path.isdir(d)]


def has_exe(name: str) -> bool:
    if shutil.which(name):
        return True
    for d in tool_dirs():
        for ext in ("", ".exe"):
            if os.path.isfile(os.path.join(d, name + ext)):
                return True
    return False


def run_capture(args: list[str], cwd: str | None = None, timeout: int = 300,
                env: dict | None = None) -> tuple[int, bytes, bytes]:
    """执行外部命令并收集输出，返回 (rc, stdout, stderr)。

    关键点：stdout/stderr 落到临时文件而不是管道。线程化的 HTTP 服务里，
    管道句柄在多线程并发 spawn 时会被互相顶掉，子进程会以非 0 退出且
    两个流全空（例如 pandoc rc=5 却没有任何报错），排查起来毫无线索。
    用文件句柄就没有这层共享，同时 stdin 一律切断，避免继承无效句柄。
    """
    with tempfile.TemporaryFile() as fout, tempfile.TemporaryFile() as ferr:
        with PROC_LOCK:
            proc = subprocess.run(
                args, cwd=cwd, stdout=fout, stderr=ferr, stdin=subprocess.DEVNULL,
                timeout=timeout, env=env, close_fds=True, **subprocess_kwargs(),
            )
        fout.seek(0)
        ferr.seek(0)
        out = fout.read()
        err = ferr.read()
    return proc.returncode, out, err


def run_capture_text(args: list[str], cwd: str | None = None, timeout: int = 300,
                     env: dict | None = None) -> tuple[int, str, str]:
    rc, out, err = run_capture(args, cwd=cwd, timeout=timeout, env=env)
    return rc, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


def subprocess_env() -> dict:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    extra = os.pathsep.join(tool_dirs())
    if extra:
        env["PATH"] = extra + os.pathsep + env.get("PATH", "")
    return env
