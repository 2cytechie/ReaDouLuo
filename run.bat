@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONPATH=%CD%"

set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo [错误] 未找到 .venv，请先双击 install.bat 完成安装。
  pause
  exit /b 1
)
if not exist "链接.txt" (
  echo [错误] 未找到 链接.txt，请在本目录创建并每行填入一条账号直连链接（参考 links.example.txt）。
  pause
  exit /b 1
)

echo ============================================
echo  运行日常（读取 链接.txt，可多行多账号）
echo ============================================
"%PY%" -u -m replica.cli daily --file "链接.txt" --headless --daily-run %*
set "RC=%ERRORLEVEL%"
echo.
if "%RC%"=="0" (
  echo [完成] 运行结束（退出码 0），结果见 open_verify 下最新输出目录的 summary.json。
) else (
  echo [注意] 运行结束但退出码为 %RC%，请查看上方日志与 open_verify 下最新 summary.json。
)
pause
exit /b %RC%
