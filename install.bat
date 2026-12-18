@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"

echo ============================================
echo  ReaDouLuo 日常编排 - Windows 安装脚本
echo ============================================
echo.

rem 选择 Python：优先 py -3，其次 python
set "PY_CMD="
where py >nul 2>nul && set "PY_CMD=py -3"
if not defined PY_CMD (
  where python >nul 2>nul && set "PY_CMD=python"
)
if not defined PY_CMD (
  echo [错误] 未找到 Python。请先安装 Python 3.9 或更高版本，并勾选 "Add python.exe to PATH"。
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo [1/4] 创建虚拟环境 .venv ...
  %PY_CMD% -m venv ".venv"
  if errorlevel 1 goto :fail
) else (
  echo [1/4] 已存在 .venv，跳过创建
)

set "PY=.venv\Scripts\python.exe"

echo [2/4] 升级 pip ...
"%PY%" -m pip install --upgrade pip
if errorlevel 1 goto :fail

echo [3/4] 安装依赖（playwright / opencv-python / numpy）...
"%PY%" -m pip install -r "requirements.txt"
if errorlevel 1 goto :fail

echo [4/4] 安装 Chromium（Playwright）...
"%PY%" -m playwright install chromium
if errorlevel 1 goto :fail

echo.
echo [完成] 安装成功。下一步：
echo   1. 在 链接.txt 填入各账号直连链接（每行一条）
echo   2. 双击 run.bat 运行完整日常
pause
exit /b 0

:fail
echo.
echo [失败] 安装未完成，请检查上方错误信息（网络/代理/权限）。
pause
exit /b 1
