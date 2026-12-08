"""Pandoc Studio 本地服务：零第三方依赖（标准库 http.server）。

启动：python server.py [--port 8765] [--no-browser]
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import mimetypes
import os
import random
import re
import socket
import string
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from engine import paths  # noqa: E402

ROOT = paths.resource_root()
STATIC = paths.resource("static")
OUTPUT = paths.user_dir("output")
WORK = paths.user_dir(".work")

from engine import converter, opts as opts_mod  # noqa: E402
from engine import authors as authors_mod  # noqa: E402
from engine import fonts as fonts_mod  # noqa: E402
from engine import housekeeping  # noqa: E402
from engine import html as html_engine  # noqa: E402
from engine import importer  # noqa: E402
from engine import localfile  # noqa: E402
from engine import pdf2md  # noqa: E402
from engine import deepseek  # noqa: E402
from engine import tools  # noqa: E402
from engine import webpdf  # noqa: E402

# 图片以 data URI 内嵌在 Markdown 里，体积会放大约 1/3，这里放宽请求上限
MAX_BODY = 256 * 1024 * 1024
JOBS: dict[str, str] = {}
JOBS_LOCK = threading.Lock()

# PDF 转 Markdown 的后台任务：job -> 进度/结果
PDF_JOBS: dict[str, dict] = {}
PDF_LOCK = threading.Lock()

def detect_fonts() -> dict:
    """枚举本机真实字体，附带别名映射供前端校正旧配置。"""
    return fonts_mod.installed()


SAMPLE = """---
title: 从 Markdown 到任意格式
subtitle: 一个不用记命令行的排版工作台
date: 2025 年 12 月
---

# 为什么要可视化

命令行参数的记忆成本很高。`--reference-doc`、`-V geometry:margin=2.5cm`
这类参数写错一个字符，就得从头排查。

这个页面把常用的排版参数变成滑杆和色块，**改完立刻在右侧看到效果**。

## 标题层级

### 三级标题
#### 四级标题
##### 五级标题
###### 六级标题

## 正文与强调

这是一段普通正文，用来观察字号、行距和首行缩进的实际效果。
中文排版通常首行缩进两个字符，英文习惯用段间距区分段落。
可以把这两者都调成自己想要的样子。

也可以有 **加粗**、*斜体*、~~删除线~~ 和 `行内代码`。

## 列表与表格

- 第一项要点
- 第二项要点
  - 嵌套的子项
  - 另一个子项
- 第三项要点

| 格式 | 扩展名 | 适用场景 |
|------|--------|----------|
| Word | .docx | 需要批注与修订的正式文档 |
| PDF  | .pdf   | 定稿、打印、跨设备阅读 |
| LaTeX| .tex   | 论文投稿与公式排版 |

## 代码块

```python
def render(markdown: str, style: dict) -> bytes:
    \"\"\"把 markdown 渲染成目标格式\"\"\"
    for key, value in style.items():
        apply_style(key, value)
    return pandoc(markdown).to(style["target"])
```

> 引用块：好的工具应该让人忘记工具本身的存在。

---

调整左侧任意参数，右侧预览会同步变化。满意之后点「开始转换」。
"""


class Handler(BaseHTTPRequestHandler):
    server_version = "PandocStudio/1.0"
    protocol_version = "HTTP/1.1"

    # ---------- 基础工具 ----------
    def log_message(self, fmt, *args):
        if "--verbose" in sys.argv:
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8",
              extra: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if extra:
            for k, v in extra.items():
                self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, obj, code: int = 200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def _error(self, msg: str, code: int = 400, log: str = "", cmd=None):
        self._json({"ok": False, "error": msg, "log": log, "cmd": cmd or []}, code)

    def _body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return {}
        if length > MAX_BODY:
            raise ValueError("请求体过大")
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            raise ValueError("请求体不是合法 JSON：%s" % e)

    # ---------- 路由 ----------
    def do_GET(self):
        try:
            path = urllib.parse.urlparse(self.path).path
            if path in ("/", "/index.html"):
                return self._serve_file(os.path.join(STATIC, "index.html"))
            if path == "/api/status":
                return self._json(self._status())
            if path == "/api/config":
                return self._json(self._config_get())
            if path == "/api/pdf/status":
                return self._json(self._pdf_status())
            if path == "/api/pdf/markdown":
                return self._pdf_markdown()
            if path.startswith("/api/download/"):
                return self._download(path)
            if path.startswith("/static/"):
                rel = urllib.parse.unquote(path[len("/static/"):])
                base = os.path.abspath(STATIC)
                target = os.path.abspath(os.path.join(base, rel))
                # 必须落在 static 目录内部：只比较字符串前缀会放过 static-xxx 这类兄弟目录
                if target != base and not target.startswith(base + os.sep):
                    return self._send(403, b"forbidden", "text/plain")
                return self._serve_file(target)
            if path == "/favicon.ico":
                return self._send(204, b"", "image/x-icon")
            return self._send(404, b"not found", "text/plain; charset=utf-8")
        except Exception:
            traceback.print_exc()
            self._send(500, b"internal error", "text/plain; charset=utf-8")

    def do_POST(self):
        try:
            path = urllib.parse.urlparse(self.path).path
            if path == "/api/preview":
                return self.api_preview()
            if path == "/api/convert":
                return self.api_convert()
            if path == "/api/reveal":
                return self.api_reveal()
            if path == "/api/reveal-output":
                return self.api_reveal_output()
            if path == "/api/export-opts":
                return self.api_export()
            if path == "/api/local-open":
                return self.api_local_open()
            if path == "/api/open-upload":
                return self.api_open_upload()
            if path == "/api/config":
                return self.api_config_save()
            if path == "/api/model/test":
                return self.api_model_test()
            if path == "/api/pdf/convert":
                return self.api_pdf_convert()
            return self._error("未知接口", 404)
        except ValueError as e:
            self._error(str(e), 400)
        except Exception:
            traceback.print_exc()
            self._error("服务端异常，请查看控制台输出", 500)

    # ---------- 实现 ----------
    def _status(self) -> dict:
        return {
            "ok": True,
            "pandoc": converter.pandoc_version(),
            "pandocPath": converter.which_pandoc() or "",
            "engines": self._engines(),
            "browser": webpdf.find_browser() or "",
            "fonts": detect_fonts(),
            "papers": list(opts_mod.PAPERS.keys()),
            "defaults": opts_mod.DEFAULTS,
            "sample": SAMPLE,
            "outputDir": OUTPUT,
            "pdf": {
                "pymupdf": pdf2md._available(),
                "hasKey": bool(deepseek.api_key()),
                "masked": deepseek.mask_key(deepseek.api_key()),
                "model": deepseek.model_name(),
                "base": deepseek.base_url(),
                "defaultModel": deepseek.MODEL,
                "defaultBase": deepseek.BASE,
            },
            "retention": {
                "undownloaded": housekeeping.KEEP_UNDOWNLOADED,
                "downloaded": housekeeping.KEEP_AFTER_DOWNLOAD,
            },
        }

    @staticmethod
    def _engines() -> dict:
        out = {}
        for name in ("xelatex", "pdflatex", "lualatex"):
            out[name] = converter.has_exe(name)
        out["web"] = bool(webpdf.find_browser())
        return out

    def _serve_file(self, path: str, download_name: str | None = None):
        if not os.path.isfile(path):
            return self._send(404, b"not found", "text/plain; charset=utf-8")
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        with open(path, "rb") as f:
            data = f.read()
        extra = {}
        if download_name:
            extra["Content-Disposition"] = _content_disposition(download_name)
        self._send(200, data, ctype, extra)

    def _download(self, path: str):
        parts = path[len("/api/download/"):].split("/", 1)
        if len(parts) != 2:
            return self._error("下载地址无效", 400)
        job, rel = urllib.parse.unquote(parts[0]), urllib.parse.unquote(parts[1])
        if not re.fullmatch(r"[A-Za-z0-9_\-]{4,40}", job):
            return self._error("下载地址无效", 400)

        # 批量转换时文件在子目录里，逐段校验后拼接
        segs = [seg for seg in rel.split("/") if seg]
        if not segs or any(seg in (".", "..") or "\\" in seg for seg in segs):
            return self._error("下载地址无效", 400)
        base = os.path.abspath(os.path.join(OUTPUT, job))
        target = os.path.abspath(os.path.join(base, *segs))
        if not target.startswith(base + os.sep) or not os.path.isfile(target):
            return self._error("文件不存在", 404)
        # 先登记再发送，避免客户端已经读到文件、而元信息还没落盘
        housekeeping.mark_downloaded(base, "/".join(segs))
        return self._serve_file(target, download_name=segs[-1])

    def api_local_open(self):
        data = self._body()
        path = str(data.get("path") or "")
        ext = os.path.splitext(path)[1].lower()
        # PDF 走视觉识别；纯文本直接读；其余交给 pandoc 转成 Markdown
        if ext == ".pdf":
            return self._json(localfile.read_pdf(path))
        if ext in localfile.MD_EXT:
            return self._json(localfile.read_md(path))
        return self._json(importer.to_markdown(path))

    def api_open_upload(self):
        """拖拽或浏览器模式下打开文件：前端拿不到绝对路径，直接把字节送上来。

        原先这些文件被前端当纯文本读（readAsText），docx 是 zip 包，读出来
        就是满屏乱码。现在统一落到 inbox 再用同一套 pandoc 转换，结果与
        「打开」按钮走 native 对话框时完全一致。
        """
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        name = (qs.get("name") or ["document"])[0]
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return self._error("没有收到文件内容")
        if length > MAX_BODY:
            return self._error("文件超过 %d MB" % (MAX_BODY // (1024 * 1024)))
        raw = self.rfile.read(length)
        return self._json(importer.to_markdown_bytes(raw, name))

    # ---------- 模型服务配置 ----------
    def _config_get(self) -> dict:
        key = deepseek.api_key()
        return {
            "ok": True,
            "hasKey": bool(key),
            "masked": deepseek.mask_key(key),
            "base": deepseek.base_url(),
            "model": deepseek.model_name(),
            "defaultBase": deepseek.BASE,
            "defaultModel": deepseek.MODEL,
            "pymupdf": pdf2md._available(),
        }

    def api_config_save(self):
        data = self._body()
        patch: dict[str, str] = {}
        if "api_key" in data:
            patch["api_key"] = str(data.get("api_key") or "").strip()
        if "base" in data:
            patch["base"] = str(data.get("base") or "").strip()
        if "model" in data:
            patch["model"] = str(data.get("model") or "").strip()
        if data.get("clear"):
            patch["api_key"] = ""
        if patch:
            deepseek.save_config(patch)
        return self._json(self._config_get())

    def api_model_test(self):
        data = self._body()
        return self._json(deepseek.test_connection(
            base=str(data.get("base") or ""),
            key=str(data.get("api_key") or ""),
            model=str(data.get("model") or ""),
        ))

    # ---------- PDF -> Markdown -> 目标格式 ----------
    def api_pdf_convert(self):
        data = self._body()
        raw_b64 = str(data.get("pdf") or "")
        if not raw_b64:
            return self._error("没有收到 PDF 数据", 400)
        name = str(data.get("name") or "document.pdf")
        if not pdf2md._available():
            return self._error("当前环境缺少 PyMuPDF，无法解析 PDF", 500)
        if not deepseek.api_key():
            return self._error("请先在「设置 → 模型服务」里配置 API Key", 400)

        try:
            pdf_bytes = base64.b64decode(raw_b64)
        except Exception:  # noqa: BLE001
            return self._error("PDF 数据无效", 400)
        if not pdf_bytes.startswith(b"%PDF"):
            return self._error("文件不是有效的 PDF", 400)

        o = opts_mod.normalize(data.get("options"), data.get("target"))
        stem = converter.safe_stem(name)
        job = time.strftime("%Y%m%d_%H%M%S_") + "".join(
            random.choices(string.ascii_lowercase + string.digits, k=4))
        job_dir = os.path.join(OUTPUT, job)
        os.makedirs(job_dir, exist_ok=True)

        with PDF_LOCK:
            # 控制内存：只保留最近 20 个任务
            if len(PDF_JOBS) > 20:
                for old in sorted(PDF_JOBS, key=lambda k: PDF_JOBS[k].get("started", 0))[:5]:
                    PDF_JOBS.pop(old, None)
            try:
                total_pages = pdf2md.page_count(pdf_bytes)
            except Exception:  # noqa: BLE001
                total_pages = 0
            PDF_JOBS[job] = {
                "stage": "queued", "page": 0, "total": total_pages, "started": time.time(),
                "done": False, "ok": None, "error": "", "markdown": "",
                "name": stem, "target": o["target"], "dir": job_dir,
            }

        args = (job, job_dir, stem, pdf_bytes, o)
        threading.Thread(target=self._run_pdf_job, args=args, daemon=True).start()
        return self._json({"ok": True, "job": job, "stem": stem, "total": total_pages})

    def _run_pdf_job(self, job, job_dir, stem, pdf_bytes, o):
        state = PDF_JOBS.get(job)

        def on_progress(done, total, stage):
            if not state:
                return
            state["page"] = done
            state["total"] = total
            state["stage"] = stage

        try:
            result = pdf2md.convert(pdf_bytes, deepseek.api_key(), on_progress=on_progress)
            md = result["markdown"]
            if not md.strip():
                raise pdf2md.PdfError("没有从 PDF 中提取到任何内容")
            # 先清掉标题下的作者/单位/页脚信息，编辑器里看到的直接是干净正文
            if o["extra"].get("strip_author", True):
                md, removed = authors_mod.strip_author_block(md)
                state["stripped"] = removed
            state["markdown"] = md
            state["figures"] = result.get("figures", 0)
            state["pages"] = result.get("pages", 0)
            state["usage"] = result.get("usage", {})
            state["failed"] = result.get("failed", [])
            state["stage"] = "convert"

            # 再把 Markdown 转成目标格式
            r = converter.convert_one(md, o, job_dir, stem)
            rel = os.path.basename(r["path"])
            state["item"] = {
                "name": rel,
                "path": rel,
                "url": "/api/download/%s/%s" % (job, urllib.parse.quote(rel)),
                "size": os.path.getsize(r["path"]),
                "target": o["target"],
            }
            state["log"] = r.get("log", "")
            housekeeping.prune(job_dir, [r["path"]])
            housekeeping.write_meta(job_dir, [rel])
            with JOBS_LOCK:
                JOBS[job] = job_dir
            state["ok"] = True
        except deepseek.DeepSeekError as e:
            state["ok"] = False
            state["error"] = e.message
        except converter.ConvertError as e:
            state["ok"] = False
            state["error"] = e.message
            state["log"] = e.log or ""
        except pdf2md.PdfError as e:
            state["ok"] = False
            state["error"] = e.message
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            state["ok"] = False
            state["error"] = str(e)
        finally:
            state["done"] = True
            state["stage"] = "done" if state.get("ok") else "failed"

    def _pdf_status(self):
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        job = (query.get("job") or [""])[0]
        state = PDF_JOBS.get(job)
        if not state:
            return self._json({"ok": False, "error": "任务不存在或已过期"})
        return self._json({
            "ok": True,
            "done": state["done"],
            "stage": state["stage"],
            "page": state["page"],
            "total": state["total"],
            "success": state["ok"],
            "error": state["error"],
            "figures": state.get("figures", 0),
            "pages": state.get("pages", 0),
            "usage": state.get("usage", {}),
            "item": state.get("item"),
            "failed": state.get("failed", []),
            "log": state.get("log", ""),
            "stem": state["name"],
        })

    def _pdf_markdown(self):
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        job = (query.get("job") or [""])[0]
        state = PDF_JOBS.get(job)
        if not state or not state.get("markdown"):
            return self._json({"ok": False, "error": "Markdown 尚未生成"})
        return self._json({"ok": True, "markdown": state["markdown"], "stem": state["name"]})


    def api_preview(self):
        data = self._body()
        md = str(data.get("markdown") or "")
        if len(md) > 64 * 1024 * 1024:
            return self._error("文档过长，预览最多支持 64MB（含内嵌图片）", 413)
        o = opts_mod.normalize(data.get("options"), data.get("target"))
        source_dir = str(data.get("sourceDir") or "")
        workdir = os.path.join(WORK, "preview")
        result = converter.preview_html(md, o, workdir, source_dir=source_dir)
        if not result.get("ok"):
            return self._json({"ok": False, "error": result.get("error", ""), "html": "", "css": ""})
        return self._json(result)

    def api_convert(self):
        data = self._body()
        docs = data.get("docs") or []
        if not isinstance(docs, list) or not docs:
            return self._error("没有收到待转换的文档")
        want = str(data.get("target") or (data.get("options") or {}).get("target") or "")
        if want and want not in opts_mod.VALID_TARGETS:
            return self._error("不支持的输出格式：%s" % want, 400)
        o = opts_mod.normalize(data.get("options"), data.get("target"))
        make_zip = bool(data.get("zip"))
        job = time.strftime("%Y%m%d_%H%M%S_") + "".join(
            random.choices(string.ascii_lowercase + string.digits, k=4))
        job_dir = os.path.join(OUTPUT, job)
        os.makedirs(job_dir, exist_ok=True)

        results, errors, logs = [], [], []
        first_cmd = ""
        used_stems: dict[str, int] = {}
        all_media: list[str] = []
        zip_arcs: dict[str, str] = {}
        for item in docs[:50]:
            name = str(item.get("name") or "document.md")
            content = str(item.get("content") or "")
            source_dir = str(item.get("sourceDir") or "")
            stem = converter.safe_stem(name)
            # 同名文件会互相覆盖，这里加序号区分（导出名仍保留原始文件名）
            seen = used_stems.get(stem, 0)
            used_stems[stem] = seen + 1
            if seen:
                stem = "%s-%d" % (stem, seen + 1)
            sub = os.path.join(job_dir, stem if len(docs) > 1 else "")
            sub = sub if sub else job_dir
            try:
                r = converter.convert_one(content, o, sub, stem, source_dir=source_dir)
                rel = os.path.relpath(r["path"], job_dir).replace("\\", "/")
                media_rel: list[str] = []
                for mp in (r.get("media") or []):
                    mp = os.path.abspath(mp)
                    mr = os.path.relpath(mp, job_dir).replace("\\", "/")
                    media_rel.append(mr)
                    zip_arcs[mp] = mr
                    all_media.append(mp)
                results.append({
                    "name": os.path.basename(r["path"]),
                    "path": rel,
                    "url": "/api/download/%s/%s" % (job, urllib.parse.quote(rel)),
                    "size": os.path.getsize(r["path"]),
                    "target": o["target"],
                    "media": media_rel,
                })
                if not first_cmd:
                    first_cmd = r.get("cmd", "")
                logs.append("[%s] %s" % (stem, r["log"] or "OK"))
            except converter.ConvertError as e:
                errors.append({"name": name, "error": e.message, "log": e.log,
                               "cmd": converter.format_cmd(e.cmd)})
                logs.append("[%s] 失败：%s" % (stem, e.message))
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                errors.append({"name": name, "error": str(e), "log": "", "cmd": ""})

        zip_url = ""
        # Markdown 产物带图片时必须一起打包，单独一个 .md 下载过去图片路径是断的
        zip_needed = bool(make_zip or (o["target"] == "markdown" and all_media))
        if zip_needed and results:
            zpath = os.path.join(job_dir, "pandoc-studio-%s.zip" % o["target"])
            converter.zip_outputs(
                [os.path.join(job_dir, r["path"]) for r in results] + all_media,
                zpath, zip_arcs)
            zip_url = "/api/download/%s/%s" % (job, urllib.parse.quote(os.path.basename(zpath)))

        # 只保留最终产物：md / css / tex / 公式图片等过程文件立刻出清
        finals = [os.path.join(job_dir, r["path"]) for r in results] + all_media
        if zip_url:
            finals.append(os.path.join(job_dir, os.path.basename(zpath)))
        housekeeping.prune(job_dir, finals)
        housekeeping.write_meta(
            job_dir, [os.path.relpath(p, job_dir).replace("\\", "/") for p in finals])

        with JOBS_LOCK:
            JOBS[job] = job_dir

        cmd = first_cmd
        if not cmd and results:
            try:
                probe = converter.build_command(
                    os.path.join(job_dir, "sample.md"), o,
                    "sample." + converter.TARGET_EXT.get(o["target"], "docx"), job_dir)
                cmd = converter.format_cmd(probe)
            except Exception:
                cmd = ""

        return self._json({
            "ok": bool(results),
            "job": job,
            "dir": job_dir,
            "items": results,
            "errors": errors,
            "zip": zip_url,
            "log": "\n".join(logs),
            "cmd": cmd,
        })

    def api_reveal(self):
        data = self._body()
        job = str(data.get("job") or "")
        if not re.fullmatch(r"[A-Za-z0-9_\-]{4,40}", job):
            return self._error("参数无效", 400)
        target = os.path.join(OUTPUT, job)
        if not os.path.isdir(target):
            return self._error("目录不存在", 404)
        return self._json(self._reveal_path(target))

    def api_reveal_output(self):
        os.makedirs(OUTPUT, exist_ok=True)
        return self._json(self._reveal_path(OUTPUT))

    @staticmethod
    def _reveal_path(target: str):
        try:
            if sys.platform.startswith("win"):
                os.startfile(target)  # noqa: S606
            elif sys.platform == "darwin":
                os.system('open "%s"' % target)
            else:
                os.system('xdg-open "%s"' % target)
            return {"ok": True}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": "无法打开目录：%s" % e}

    def api_export(self):
        """把当前参数导出成一份可执行的 shell 命令。"""
        data = self._body()
        o = opts_mod.normalize(data.get("options"), data.get("target"))
        workdir = os.path.join(WORK, "export")
        os.makedirs(workdir, exist_ok=True)
        try:
            if o["target"] == "pdf" and o["extra"]["pdf_engine"] == "web":
                browser = webpdf.find_browser()
                if browser:
                    return self._json({"ok": True, "cmd": (
                        "pandoc input.md -o doc.html --standalone --embed-resources --css=doc.css --mathml\n"
                        '%s --headless=new --no-pdf-header-footer --print-to-pdf=output.pdf "file:///%%cd%%/doc.html"'
                        % browser)})
            args = converter.build_command(
                "input.md", o, "output." + converter.TARGET_EXT.get(o["target"], "docx"), workdir)
            return self._json({"ok": True, "cmd": converter.format_cmd(args)})
        except Exception as e:  # noqa: BLE001
            return self._error(str(e), 500)


def _content_disposition(filename: str) -> str:
    """中文文件名必须用 RFC 5987 编码，否则 HTTP 头按 latin-1 编码会直接抛错。"""
    ascii_name = filename.encode("ascii", "replace").decode("ascii").replace('"', "")
    if not ascii_name.strip(". ") or ascii_name.startswith("?"):
        ascii_name = "download" + (os.path.splitext(filename)[1] or "")
    return "attachment; filename=\"%s\"; filename*=UTF-8''%s" % (
        ascii_name, urllib.parse.quote(filename, safe=""))


def find_port(start: int) -> int:
    # 不能开 SO_REUSEADDR：Windows 下会让第二个实例也绑到同一端口，
    # 结果浏览器打开的是旧服务，页面看起来像没更新。
    for port in range(start, start + 40):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError("找不到可用端口")


class StudioServer(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True


def open_browser(url: str) -> None:
    """优先用 Edge / Chrome 打开页面，失败再回退系统默认浏览器。"""
    if sys.platform.startswith("win"):
        browser = webpdf.find_browser()
        if browser:
            try:
                subprocess.Popen(
                    [browser, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return
            except Exception:
                pass
    webbrowser.open(url)


def _fix_console() -> None:
    """统一切到 UTF-8 控制台，避免中文在不同代码页里乱码。"""
    if sys.platform != "win32":
        return
    try:
        os.system("chcp 65001 >nul 2>nul")  # noqa: S605
    except Exception:
        pass
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def main():
    _fix_console()
    ap = argparse.ArgumentParser(description="Pandoc Studio 本地服务")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--verbose", action="store_true")
    args, _ = ap.parse_known_args()

    print("  正在检查环境...", flush=True)
    os.makedirs(OUTPUT, exist_ok=True)
    os.makedirs(WORK, exist_ok=True)

    # 后台回收：未下载的文件 120 秒后清掉，下载完的 30 秒后清掉
    housekeeping.start_janitor(OUTPUT)
    gone = housekeeping.sweep(OUTPUT)
    if gone["dirs"] or gone["files"]:
        print("   已清理残留产物：%d 个目录 / %d 个文件（%.1f MB）"
              % (gone["dirs"], gone["files"], gone["bytes"] / 1048576.0))

    ver = converter.pandoc_version()
    if not ver:
        print("!! 未检测到 pandoc，请先安装：https://pandoc.org/installing.html")
    else:
        print("   pandoc: %s" % ver, flush=True)
    eng = Handler._engines()
    found = ", ".join(k for k, v in eng.items() if v)
    print("   PDF 引擎: " + (found or "未找到（仅可输出 docx/latex/html）"), flush=True)

    port = find_port(args.port)
    url = "http://%s:%d/" % ("127.0.0.1" if args.host in ("0.0.0.0", "") else args.host, port)
    httpd = StudioServer((args.host, port), Handler)

    print("\n  Pandoc Studio 已启动", flush=True)
    print("  → %s" % url, flush=True)
    print("  如果浏览器没有自动打开，请把上面的地址复制到 Edge。", flush=True)
    print("  输出目录: %s" % OUTPUT, flush=True)
    print("  这个窗口就是服务本体，关闭它会停止服务。", flush=True)
    print("  按 Ctrl+C 停止\n", flush=True)

    if not args.no_browser:
        threading.Timer(0.8, lambda: open_browser(url)).start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
