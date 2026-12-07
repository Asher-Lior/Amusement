"""Pandoc Studio 桌面版：原生窗口 + 内嵌 WebView2 渲染现有界面。

本质：在后台线程里跑原有的 HTTP 服务，主线程用 pywebview 弹一个真正的
桌面窗口加载界面。用户看到的是独立软件窗口（有图标、任务栏、可缩放），
但界面仍由 HTML/CSS/JS 提供，复用浏览器全部渲染能力。

用法：
    python desktop.py [--debug] [--port 8765]

打包后（PandocStudio Desktop.exe）双击即可，无需浏览器、无需命令行。
"""
from __future__ import annotations

import argparse
import os
import sys
import threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# 复用 server.py 里已经实现好的请求处理与服务器类
import server as srv  # noqa: E402


class Api:
    """暴露给页面 JS 的桌面能力。"""

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")
        self.window = None

    def download(self, url: str) -> bool:
        """用系统默认浏览器打开下载链接，交给浏览器完成真正的下载。"""
        if not url:
            return False
        full = self.base_url + url if url.startswith("/") else url
        try:
            srv.open_browser(full)
            return True
        except Exception:
            return False

    def pick_files(self):
        """弹出 Windows 原生文件对话框，返回所选文件的绝对路径。

        返回 [] 表示用户取消；返回 None 表示对话框不可用（调用方据此回退到
        页面的 <input type=file>）。界面上的「打开」走这里，而不是在页面里
        自绘一个文件浏览器：原生对话框能直接拿到绝对路径，md 所在目录也就
        成了图片等资源的根目录。
        """
        if self.window is None:
            return None
        try:
            import webview
            # pywebview 4.x 用 OPEN_DIALOG，5.x 起改用 FileDialog.OPEN（前者已废弃）
            fd = getattr(webview, "FileDialog", None)
            dialog_type = fd.OPEN if fd is not None else 10
            picked = self.window.create_file_dialog(
                dialog_type,
                allow_multiple=True,
                # 第一个过滤器就是对话框的默认选项：必须把所有支持格式都列进去，
                # 否则默认只显示 *.md，其它格式看起来"找不到"
                file_types=(
                    "所有支持的格式 (*.md;*.markdown;*.mdown;*.mkd;*.txt;*.pdf;*.docx;*.odt;"
                    "*.epub;*.html;*.htm;*.rtf;*.csv;*.tsv;*.tex;*.rst;*.org;*.ipynb;*.opml)",
                    "Markdown 与纯文本 (*.md;*.markdown;*.mdown;*.mkd;*.txt)",
                    "PDF 文档 (*.pdf)",
                    "Word / 电子书 / 网页 (*.docx;*.odt;*.epub;*.html;*.htm;*.rtf)",
                    "其它文档 (*.csv;*.tsv;*.tex;*.rst;*.org;*.ipynb;*.opml)",
                    "所有文件 (*.*)",
                ),
            )
        except Exception:
            return None
        return [str(p) for p in (picked or [])]


def _icon_path() -> str:
    """返回窗口图标路径（若存在）。打包/源码两处都找。"""
    candidates = [
        os.path.join(srv.ROOT, "app.ico"),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.ico"),
    ]
    for p in candidates:
        if os.path.isfile(p):
            return p
    return ""


def _start_http(port: int):
    """后台启动 HTTP 服务，返回 (httpd, url)。端口被占用时自动 +1 避让。"""
    os.makedirs(srv.OUTPUT, exist_ok=True)
    os.makedirs(srv.WORK, exist_ok=True)

    # 与原服务一致的后台回收
    try:
        srv.housekeeping.start_janitor(srv.OUTPUT)
        srv.housekeeping.sweep(srv.OUTPUT)
    except Exception:
        pass

    actual = srv.find_port(port)
    httpd = srv.StudioServer(("127.0.0.1", actual), srv.Handler)
    url = "http://127.0.0.1:%d/" % actual
    return httpd, url


def _serve(httpd):
    try:
        httpd.serve_forever(poll_interval=0.2)
    except Exception:
        pass


def main() -> int:
    ap = argparse.ArgumentParser(description="Pandoc Studio 桌面版")
    ap.add_argument("--debug", action="store_true", help="显示 WebView 调试工具")
    ap.add_argument("--port", type=int, default=8765)
    args, _ = ap.parse_known_args()

    httpd, url = _start_http(args.port)
    thread = threading.Thread(target=_serve, args=(httpd,), daemon=True)
    thread.start()

    print("Pandoc Studio 桌面版启动中：%s" % url, flush=True)

    try:
        import webview
    except Exception as exc:
        # 极端情况下 WebView 组件不可用：回退到系统浏览器，服务照常提供
        print("原生窗口组件不可用（%s），改用浏览器打开。" % exc, flush=True)
        srv.open_browser(url)
        print("服务运行中：%s，关闭此窗口即停止。" % url, flush=True)
        try:
            while True:
                import time
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
        finally:
            httpd.shutdown()
            httpd.server_close()
        return 0

    # ?desktop=1 让前端识别原生窗口环境（下载走系统浏览器）
    desktop_url = url + "?desktop=1"
    api = Api(url)
    window = webview.create_window(
        "Pandoc Studio",
        desktop_url,
        js_api=api,
        width=1360,
        height=860,
        min_size=(900, 600),
        resizable=True,
        fullscreen=False,
        background_color="#0f172a",
        confirm_close=False,
        text_select=True,
    )
    # 原生文件对话框需要窗口句柄
    api.window = window

    def on_closing():
        # 窗口关闭时停掉后台 HTTP 服务，让进程干净退出
        try:
            httpd.shutdown()
        except Exception:
            pass

    try:
        window.events.closing += on_closing
    except Exception:
        pass

    icon = _icon_path()
    start_kwargs = dict(debug=args.debug, gui="edgechromium")
    if icon:
        start_kwargs["icon"] = icon
    try:
        webview.start(**start_kwargs)
    except Exception as exc:
        # WebView2 Runtime 缺失等：回退到浏览器，保证软件依然可用
        print("原生窗口启动失败（%s），改用浏览器打开。" % exc, flush=True)
        srv.open_browser(url)
        print("服务运行中：%s" % url, flush=True)
        try:
            while True:
                import time
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
    finally:
        on_closing()
        try:
            httpd.server_close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
