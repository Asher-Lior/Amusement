"""本地文件读取：按绝对路径读出 Markdown 文本或 PDF 字节。

路径来自系统文件对话框（桌面版），不提供目录遍历能力，
避免把任意文件暴露给页面。
"""
from __future__ import annotations

import base64
import os

MD_EXT = {".md", ".markdown", ".mdown", ".mkd", ".txt"}
PDF_EXT = {".pdf"}

# PDF 走 base64 传给前端，再回传给转换接口，限制单文件体积避免内存爆掉
MAX_PDF_BYTES = 80 * 1024 * 1024


def _norm(path: str) -> str:
    path = str(path or "").strip()
    if not path:
        return ""
    path = os.path.expandvars(os.path.expanduser(path))
    return os.path.normpath(path)


def read_md(path: str) -> dict:
    """读取一个本地 Markdown 文本文件，返回内容与其所在目录。"""
    p = _norm(path)
    if not p or not os.path.isfile(p):
        return {"ok": False, "error": "文件不存在：%s" % path}
    ext = os.path.splitext(p)[1].lower()
    if ext not in MD_EXT:
        return {"ok": False, "error": "只支持打开 Markdown / 文本文件（%s）" % ext}
    try:
        if os.path.getsize(p) > 64 * 1024 * 1024:
            return {"ok": False, "error": "文件超过 64MB，无法打开"}
        with open(p, "r", encoding="utf-8-sig") as f:
            text = f.read()
    except UnicodeDecodeError:
        return {"ok": False, "error": "文件不是 UTF-8 文本，请另存为 UTF-8 后重试"}
    except OSError as e:
        return {"ok": False, "error": "无法读取文件：%s" % e}
    return {"ok": True, "name": os.path.basename(p), "dir": os.path.dirname(os.path.abspath(p)),
            "path": os.path.abspath(p), "content": text}


def read_pdf(path: str) -> dict:
    """读取本地 PDF 的原始字节（base64），交给前端的 PDF 转换流程。"""
    p = _norm(path)
    if not p or not os.path.isfile(p):
        return {"ok": False, "error": "文件不存在：%s" % path}
    if os.path.splitext(p)[1].lower() not in PDF_EXT:
        return {"ok": False, "error": "不是 PDF 文件"}
    try:
        size = os.path.getsize(p)
        if size > MAX_PDF_BYTES:
            return {"ok": False, "error": "PDF 超过 %d MB，无法处理"
                    % (MAX_PDF_BYTES // (1024 * 1024))}
        with open(p, "rb") as f:
            data = f.read()
    except OSError as e:
        return {"ok": False, "error": "无法读取文件：%s" % e}
    if not data.startswith(b"%PDF"):
        return {"ok": False, "error": "文件不是有效的 PDF"}
    return {"ok": True, "kind": "pdf", "name": os.path.basename(p),
            "dir": os.path.dirname(os.path.abspath(p)),
            "path": os.path.abspath(p), "size": size,
            "b64": base64.b64encode(data).decode("ascii")}
