@echo off
chcp 65001 >nul
title 安装 Pandoc Studio 桌面快捷方式
cd /d "%~dp0"

set "EXE=%~dp0dist\PandocStudio Desktop.exe"
if not exist "%EXE%" (
  echo.
  echo   找不到桌面版程序：
  echo   %EXE%
  echo   请先运行 build_desktop_exe.py 打包，或把 exe 放到 dist 目录。
  echo.
  pause
  exit /b 1
)

echo.
echo   正在创建桌面快捷方式和开始菜单入口...
echo.

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ws = New-Object -ComObject WScript.Shell;" ^
  "$ico = '%~dp0app.ico';" ^
  "$exe = '%EXE%';" ^
  "$desk = [Environment]::GetFolderPath('Desktop');" ^
  "$sm = [Environment]::GetFolderPath('Programs');" ^
  "$d = $ws.CreateShortcut((Join-Path $desk 'Pandoc Studio.lnk'));" ^
  "$d.TargetPath = $exe; $d.WorkingDirectory = (Split-Path $exe);" ^
  "$d.IconLocation = $ico; $d.Description = 'Markdown 可视化排版工具'; $d.Save();" ^
  "$s = $ws.CreateShortcut((Join-Path $sm 'Pandoc Studio.lnk'));" ^
  "$s.TargetPath = $exe; $s.WorkingDirectory = (Split-Path $exe);" ^
  "$s.IconLocation = $ico; $s.Description = 'Markdown 可视化排版工具'; $s.Save();" ^
  "Write-Host '完成'"

echo.
echo   已创建：
echo     - 桌面快捷方式：Pandoc Studio
echo     - 开始菜单：Pandoc Studio
echo.
echo   现在可以从桌面图标双击启动，和常规软件一样。
echo.
pause
