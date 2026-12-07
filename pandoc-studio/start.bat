@echo off
chcp 65001 >nul
title Pandoc Studio
cd /d "%~dp0"

set "PY="
where py >nul 2>nul && py -3 -c "import sys" >nul 2>nul && set "PY=py -3"
if not defined PY (
  where python >nul 2>nul && python -c "import sys" >nul 2>nul && set "PY=python"
)

if not defined PY (
  echo.
  echo   Python 3.9+ is required: https://www.python.org/downloads/
  echo.
  pause
  exit /b 1
)

echo.
echo   Starting Pandoc Studio. Edge will open shortly.
echo   Keep this window open: it IS the local server.
echo   If no browser opens, use the URL printed below in Edge.
echo.

%PY% -u server.py %*
if errorlevel 1 (
  echo.
  echo   Service stopped. Check the messages above.
  pause
)
