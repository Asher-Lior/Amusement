#!/usr/bin/env bash
# Pandoc Studio 启动脚本（macOS / Linux）
cd "$(dirname "$0")" || exit 1

if command -v python3 >/dev/null 2>&1; then
  exec python3 server.py "$@"
elif command -v python >/dev/null 2>&1; then
  exec python server.py "$@"
else
  echo "未找到 Python，请先安装 Python 3.9 或更高版本。"
  exit 1
fi
