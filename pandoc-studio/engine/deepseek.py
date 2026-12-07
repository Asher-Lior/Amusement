"""DeepSeek 视觉接口客户端（纯标准库，零第三方依赖）。

用于把 PDF 页面图转换成 Markdown：图像按 Flash 费率计 token，与文本同价。
只保留最小必要能力：一次请求 = 一张页面图 + 提示词 -> Markdown 字符串。
"""
from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.request

from . import paths

BASE = "https://api.deepseek.com"
MODEL = "deepseek-flash"
CONFIG_NAME = "config.json"

# 单页上限：公式密集的文章输出会很长，给足空间（Flash 最大输出 384K）
MAX_OUTPUT_TOKENS = 16000


def config_path() -> str:
    return os.path.join(paths.secret_root(), CONFIG_NAME)


def load_config() -> dict:
    try:
        with open(config_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_config(patch: dict) -> dict:
    data = load_config()
    for k, v in (patch or {}).items():
        if k in ("api_key", "model", "base"):
            data[k] = str(v or "")
    try:
        os.makedirs(os.path.dirname(config_path()), exist_ok=True)
        with open(config_path(), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError:
        pass
    return data


def api_key() -> str:
    return str(load_config().get("api_key") or "").strip()


def base_url() -> str:
    """接口地址，默认 DeepSeek 官方；填自建网关/兼容服务即可替换。"""
    v = str(load_config().get("base") or "").strip().rstrip("/")
    return v or BASE


def model_name() -> str:
    v = str(load_config().get("model") or "").strip()
    return v or MODEL


def mask_key(key: str) -> str:
    k = str(key or "").strip()
    if not k:
        return ""
    if len(k) <= 10:
        return "*" * len(k)
    return k[:4] + "·" * 6 + k[-4:]


class DeepSeekError(Exception):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.message = message
        self.status = status


def chat_vision(key: str, system: str, user_text: str, image_png: bytes,
                detail: str = "high", timeout: int = 240) -> dict:
    """发送一张 PNG 页面图，返回 {text, usage}。"""
    if not key:
        raise DeepSeekError("未配置 DeepSeek API Key")
    data_url = "data:image/png;base64," + base64.b64encode(image_png).decode("ascii")
    payload = {
        "model": model_name(),
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": [
                {"type": "text", "text": user_text},
                {"type": "image_url",
                 "image_url": {"url": data_url, "detail": detail}},
            ]},
        ],
        "temperature": 0.0,
        "max_tokens": MAX_OUTPUT_TOKENS,
    }
    req = urllib.request.Request(
        base_url() + "/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + key},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            pass
        msg = _extract_error(body) or ("HTTP %d" % e.code)
        if e.code in (401, 403):
            msg = "API Key 无效或无权限：" + msg
        elif e.code == 402:
            msg = "账户余额不足：" + msg
        elif e.code == 429:
            msg = "请求过于频繁，请稍后重试：" + msg
        raise DeepSeekError(msg, e.code) from None
    except urllib.error.URLError as e:
        raise DeepSeekError("无法连接模型服务：%s" % (e.reason,)) from None
    except TimeoutError:
        raise DeepSeekError("连接模型服务超时，请检查网络或稍后重试") from None

    try:
        obj = json.loads(raw)
    except ValueError:
        raise DeepSeekError("返回内容不是合法 JSON") from None

    choices = obj.get("choices") or []
    if not choices:
        raise DeepSeekError(_extract_error(raw) or "模型没有返回结果")
    msg = choices[0].get("message") or {}
    text = msg.get("content") or ""
    if not text:
        # 思考模式可能只给了 reasoning，没有最终内容
        text = msg.get("reasoning_content") or ""
    return {"text": text, "usage": obj.get("usage") or {}}


def test_connection(base: str = "", key: str = "", model: str = "") -> dict:
    """探测接口是否可用：GET /models 不消耗 token，失败再退回一次极小的对话请求。"""
    b = (str(base or "").strip().rstrip("/")) or base_url()
    k = str(key or "").strip() or api_key()
    m = str(model or "").strip() or model_name()
    if not k:
        return {"ok": False, "error": "未配置 API Key"}
    req = urllib.request.Request(
        b + "/models",
        headers={"Authorization": "Bearer " + k, "Accept": "application/json"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            pass
        msg = _extract_error(body) or ("HTTP %d" % e.code)
        if e.code in (401, 403):
            msg = "API Key 无效或无权限：" + msg
        return {"ok": False, "status": e.code, "error": msg}
    except urllib.error.URLError as e:
        return {"ok": False, "error": "无法连接 %s：%s" % (b, e.reason)}
    except TimeoutError:
        return {"ok": False, "error": "连接超时：%s" % b}

    ids = []
    try:
        obj = json.loads(raw)
        for it in (obj.get("data") or []):
            if isinstance(it, dict) and it.get("id"):
                ids.append(str(it["id"]))
    except (ValueError, AttributeError):
        pass
    return {"ok": True, "base": b, "model": m, "models": ids[:60],
            "known": (not ids) or (m in ids)}


def _extract_error(body: str) -> str:
    try:
        obj = json.loads(body)
        err = obj.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or err.get("type") or "")
        if isinstance(err, str):
            return err
        return str(obj.get("message") or "")
    except (ValueError, AttributeError):
        return (body or "").strip()[:200]
