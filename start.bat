@echo off
chcp 65001 >nul
cd /d "%~dp0"
title 光伏外贸获客 Agent

rem 优先用 py 启动器，其次用 PATH 里的 python（都不写死绝对路径）
set "PY=py -3"
py -3 --version >nul 2>nul
if errorlevel 1 (
  python --version >nul 2>nul
  if errorlevel 1 (
    echo [错误] 未找到 Python，请先安装 Python 3.9+ 并勾选 "Add Python to PATH"
    pause
    exit /b 1
  )
  set "PY=python"
)

echo 正在检查依赖...
%PY% -c "import flask, requests, bs4, openpyxl, apscheduler" >nul 2>nul
if errorlevel 1 (
  echo 首次运行，正在安装依赖（需要联网，约 1-2 分钟）...
  %PY% -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
  if errorlevel 1 (
    echo [错误] 依赖安装失败，请手动执行：python -m pip install -r requirements.txt
    pause
    exit /b 1
  )
)

echo 正在启动，浏览器将自动打开 http://127.0.0.1:8765
%PY% app.py

echo.
echo [提示] 程序已退出（上方为报错信息，可截图反馈）。
pause
