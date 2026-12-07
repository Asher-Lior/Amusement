"""路径解析：兼容源码运行与 PyInstaller 打包运行。

源码运行时，静态资源和可写产物都在项目目录；打包后，静态资源从
_MEIPASS 读取，所有需要持久化的内容写到 %LOCALAPPDATA%\\Pandoc Studio，
避免 onefile 退出后临时解压目录被清掉。
"""
from __future__ import annotations

import os
import sys

FROZEN = bool(getattr(sys, "frozen", False))
_SOURCE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_BUNDLE_ROOT = getattr(sys, "_MEIPASS", _SOURCE_ROOT) if FROZEN else _SOURCE_ROOT


def resource_root() -> str:
    """只读资源根目录。"""
    return _BUNDLE_ROOT


def user_root() -> str:
    """可写数据根目录。"""
    if FROZEN:
        base = os.environ.get("LOCALAPPDATA")
        if not base:
            base = os.path.join(os.path.expanduser("~"), "AppData", "Local")
        return os.path.join(base, "Pandoc Studio")
    return _SOURCE_ROOT


def resource(*parts: str) -> str:
    """定位随程序发布的文件；在源码目录里有一份同名文件时优先用打包资源。"""
    path = os.path.join(_BUNDLE_ROOT, *parts)
    if os.path.exists(path):
        return path
    return os.path.join(_SOURCE_ROOT, *parts)


def user_dir(*parts: str) -> str:
    """定位并确保一个可写目录存在。"""
    path = os.path.join(user_root(), *parts)
    os.makedirs(path, exist_ok=True)
    return path


def secret_root() -> str:
    """放密钥等敏感配置的目录：始终在用户目录，绝不落在源码仓库里。"""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.join(
            os.path.expanduser("~"), "AppData", "Local")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(
            os.path.expanduser("~"), ".config")
    return os.path.join(base, "Pandoc Studio")
