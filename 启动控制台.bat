@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONPATH=%CD%"
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo [错误] 未找到 .venv，请先双击 install.bat 安装依赖（约首次 1-3 分钟）。
  pause
  exit /b 1
)
echo ============================================
echo  ReaDouLuo 本地 Web 控制台
echo  地址：http://127.0.0.1:8760/ （启动后自动打开浏览器）
echo  停止：在本窗口按 Ctrl+C，或直接关闭窗口
echo ============================================
"%PY%" -m replica.gui %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  echo 控制台已退出，退出码 %RC%
  pause
)
exit /b %RC%
