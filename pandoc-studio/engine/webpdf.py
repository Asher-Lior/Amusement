"""Web 引擎：把 HTML 交给 Chromium 内核打印成 PDF。

优点是与实时预览完全一致、速度快（约 2-4 秒），适合日常文档；
缺点是无法生成页码，公式排版不如 LaTeX 精细。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading

from . import tools

CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/usr/bin/microsoft-edge",
]


_LAUNCH_LOCK = threading.Lock()


def find_browser() -> str | None:
    for name in ("msedge", "chrome", "chromium", "google-chrome", "microsoft-edge"):
        p = shutil.which(name)
        if p:
            return p
    for p in CANDIDATES:
        if os.path.isfile(p):
            return p
    return None


def _valid_pdf(path: str) -> bool:
    """必须是以 %PDF 开头的有效文件，才算打印成功。"""
    try:
        if not os.path.isfile(path) or os.path.getsize(path) < 100:
            return False
        with open(path, "rb") as f:
            return f.read(5) == b"%PDF-"
    except Exception:
        return False


def print_pdf(browser: str, html_path: str, pdf_path: str, timeout: int = 120) -> tuple[int, str]:
    html_path = os.path.abspath(html_path)
    pdf_path = os.path.abspath(pdf_path)
    os.makedirs(os.path.dirname(pdf_path), exist_ok=True)

    import urllib.parse

    def to_url(p: str) -> str:
        # file:/// 后必须是正斜杠；用 quote 编码中文、空格、#、? 等
        return "file:///" + urllib.parse.quote(p.replace("\\", "/"), safe="/:")

    def build_args(profile: str, out: str) -> list[str]:
        return [
            browser,
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-background-networking",
            "--disable-sync",
            "--no-pdf-header-footer",
            "--virtual-time-budget=6000",
            "--run-all-compositor-stages-before-draw",
            "--user-data-dir=" + profile,
            "--print-to-pdf=" + out,
            to_url(html_path),
        ]

    # 关键：先打印到一个全新的临时文件，校验是有效 PDF 后再移到目标。
    # 这样不受"目标已存在旧文件/被占用/权限"影响，也不会把残留空文件误判为成功。
    # 每次用独立 profile，避免与桌面版 WebView2 或用户已开的 Edge 冲突。
    last_err = ""
    for attempt in range(3):
        work = tempfile.mkdtemp(prefix="ps-print-")
        profile = os.path.join(work, "profile")
        tmp_pdf = os.path.join(work, "out.pdf")
        try:
            with _LAUNCH_LOCK:
                rc, _out, _err = tools.run_capture_text(
                    build_args(profile, tmp_pdf), timeout=timeout)
            if _valid_pdf(tmp_pdf):
                # 原子替换：先删目标再移动，规避旧文件占用/残留
                try:
                    if os.path.exists(pdf_path):
                        os.remove(pdf_path)
                except Exception:
                    pass
                try:
                    shutil.move(tmp_pdf, pdf_path)
                except Exception:
                    # 移动失败则退化为复制
                    shutil.copyfile(tmp_pdf, pdf_path)
                if _valid_pdf(pdf_path):
                    return 0, ""
            err = _err or ""
            noise = [ln for ln in err.splitlines()
                     if ("ERROR" in ln or "error" in ln.lower())
                     and "voice_transcription" not in ln.lower()
                     and "QQBrowser" not in ln]
            last_err = ("\n".join(noise[-6:]) or "浏览器未能生成 PDF（退出码 %d）" % rc)
        except subprocess.TimeoutExpired:
            last_err = "浏览器打印超时"
        except Exception as exc:
            last_err = str(exc)
        finally:
            def cleanup(w=work):
                # Edge 主进程退出后，后台子进程可能仍在写 profile；
                # 需要多试几次并留足延迟，否则 rmtree 会失败留下 MB 级垃圾。
                import time
                for _ in range(4):
                    time.sleep(2)
                    shutil.rmtree(w, ignore_errors=True)
                    if not os.path.exists(w):
                        break
            threading.Thread(target=cleanup, daemon=True).start()
    return 1, last_err
