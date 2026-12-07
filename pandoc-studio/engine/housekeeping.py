"""产物清理：转换完成后删中间文件，下载完成后回收后台文件。

规则：
1. 转换结束立刻删掉 md / css / tex / yaml / eqimg 等过程文件，只留最终产物；
2. 后台守护线程定期扫描 output/：
   - 已下载的文件，下载 30 秒后删除（留一点时间给重复下载）；
   - 一直没下载的文件，120 秒后删除；
   - 目录空了就整目录删掉。
"""

from __future__ import annotations

import json
import os
import shutil
import threading
import time

META_NAME = ".job.json"

# 下载后保留时间 / 未下载保留时间（秒）
KEEP_AFTER_DOWNLOAD = 30
KEEP_UNDOWNLOADED = 120
SWEEP_EVERY = 30

# 万一目录里没有元信息（例如手动拷进来的），超过这个时间直接清掉
STALE_ORPHAN = 7200

_LOCK = threading.Lock()
_started = False


# ---------------------------------------------------------------- 中间文件

# 转换过程中会产出、但用户不需要的文件后缀
_TEMP_SUFFIX = (
    ".md", ".css", ".tex", ".yaml", ".yml", ".lua", ".txt",
    ".aux", ".log", ".out", ".toc", ".bak", ".html",
)

# 需要整目录删除的临时目录名
_TEMP_DIRS = ("eqimg", ".work", "work", "tmp")


def prune(job_dir: str, keep: list[str]) -> list[str]:
    """删除除最终产物以外的一切（含临时子目录）。返回删掉的数量。

    清理失败绝不能影响转换结果，因此整体包一层兜底。
    """
    try:
        return _prune_impl(job_dir, keep)
    except Exception:  # noqa: BLE001
        return []


def _prune_impl(job_dir: str, keep: list[str]) -> list[str]:
    job_dir = os.path.abspath(job_dir)
    if not os.path.isdir(job_dir):
        return []

    keep_abs = {os.path.abspath(p) for p in keep}
    keep_dirs = set()
    for p in keep_abs:
        # 保留产物所在的子目录链
        d = os.path.dirname(p)
        while d.startswith(job_dir) and d != job_dir:
            keep_dirs.add(d)
            d = os.path.dirname(d)

    removed: list[str] = []
    for entry in os.listdir(job_dir):
        full = os.path.join(job_dir, entry)
        if full in keep_abs:
            continue
        if os.path.isdir(full):
            if full in keep_dirs:
                # 子目录本身要留，继续清理里面的临时物
                removed.extend(_prune_dir(full, keep_abs))
            elif entry in _TEMP_DIRS or not any(k.startswith(full + os.sep) for k in keep_abs):
                shutil.rmtree(full, ignore_errors=True)
                removed.append(full)
            continue
        if entry == META_NAME:
            continue
        if _safe_remove(full):
            removed.append(full)
    return removed


def _prune_dir(directory: str, keep_abs: set[str]) -> list[str]:
    removed = []
    for entry in os.listdir(directory):
        full = os.path.join(directory, entry)
        if full in keep_abs:
            continue
        if os.path.isdir(full):
            if any(k.startswith(full + os.sep) for k in keep_abs):
                removed.extend(_prune_dir(full, keep_abs))
            else:
                shutil.rmtree(full, ignore_errors=True)
                removed.append(full)
        else:
            if _safe_remove(full):
                removed.append(full)
    return removed


def _safe_remove(path: str) -> bool:
    try:
        os.remove(path)
        return True
    except OSError:
        return False


# ---------------------------------------------------------------- 元信息

def write_meta(job_dir: str, files: list[str]) -> None:
    """记录这次作业的产物清单与创建时间，供后续回收。"""
    try:
        with _LOCK:
            data = {
                "created": time.time(),
                "files": {f: 0 for f in files},
            }
            with open(os.path.join(job_dir, META_NAME), "w", encoding="utf-8") as fh:
                json.dump(data, fh)
    except OSError:
        pass


def _read_meta(job_dir: str) -> dict | None:
    path = os.path.join(job_dir, META_NAME)
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data.get("files"), dict):
            return None
        return data
    except (OSError, ValueError):
        return None


def mark_downloaded(job_dir: str, rel: str) -> None:
    """记录某个文件已被下载，之后由清理线程回收。"""
    meta = _read_meta(job_dir)
    if not meta:
        return
    rel = rel.replace("\\", "/")
    if rel not in meta["files"] and not any(
            k.replace("\\", "/") == rel for k in meta["files"]):
        return
    with _LOCK:
        for k in list(meta["files"]):
            if k.replace("\\", "/") == rel:
                meta["files"][k] = time.time()
        try:
            with open(os.path.join(job_dir, META_NAME), "w", encoding="utf-8") as fh:
                json.dump(meta, fh)
        except OSError:
            pass


# ---------------------------------------------------------------- 定期回收

def sweep(output_dir: str) -> dict:
    """扫描一遍输出目录并回收。返回统计，便于排查。"""
    now = time.time()
    stat = {"dirs": 0, "files": 0, "bytes": 0}
    if not os.path.isdir(output_dir):
        return stat

    for name in os.listdir(output_dir):
        job_dir = os.path.join(output_dir, name)
        if not os.path.isdir(job_dir):
            continue

        meta = _read_meta(job_dir)
        if not meta:
            if now - _dir_mtime(job_dir) > STALE_ORPHAN:
                stat["dirs"] += 1
                shutil.rmtree(job_dir, ignore_errors=True)
            continue

        created = float(meta.get("created") or now)
        alive = 0
        for rel, ts in list(meta["files"].items()):
            path = os.path.join(job_dir, *rel.split("/"))
            if not os.path.isfile(path):
                continue
            ts = float(ts or 0)
            expired = (now - ts > KEEP_AFTER_DOWNLOAD) if ts else (now - created > KEEP_UNDOWNLOADED)
            if expired:
                stat["bytes"] += os.path.getsize(path)
                if _safe_remove(path):
                    stat["files"] += 1
            else:
                alive += 1

        if alive == 0 and not _has_payload(job_dir):
            stat["dirs"] += 1
            shutil.rmtree(job_dir, ignore_errors=True)
    return stat


def _has_payload(job_dir: str) -> bool:
    for root, _dirs, files in os.walk(job_dir):
        for f in files:
            if f != META_NAME:
                return True
    return False


def _dir_mtime(path: str) -> float:
    newest = 0.0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                newest = max(newest, os.path.getmtime(os.path.join(root, f)))
            except OSError:
                pass
    return newest or os.path.getmtime(path)


def start_janitor(output_dir: str) -> None:
    """启动后台回收线程（只启动一次）。"""
    global _started
    if _started:
        return
    _started = True

    def loop():
        while True:
            try:
                sweep(output_dir)
            except Exception:  # noqa: BLE001  回收失败不能影响服务
                pass
            time.sleep(SWEEP_EVERY)

    t = threading.Thread(target=loop, name="ps-janitor", daemon=True)
    t.start()
