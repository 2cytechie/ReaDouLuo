@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONPATH=%CD%"
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo [错误] 未找到 .venv，请先运行 install.bat
  exit /b 1
)
if not exist "链接.txt" (
  echo [错误] 未找到 链接.txt
  exit /b 1
)
if not exist "open_verify\scheduled" mkdir "open_verify\scheduled"
echo [%DATE% %TIME%] run_scheduled start args=%* >> "open_verify\scheduled\scheduler.log"
"%PY%" -u -m replica.cli daily --file "链接.txt" --headless --daily-run --entry-retries 2 --entry-retry-delay 5 %* >> "open_verify\scheduled\cli.log" 2>&1
set "RC=%ERRORLEVEL%"
echo [%DATE% %TIME%] run_scheduled finished exit=%RC% >> "open_verify\scheduled\scheduler.log"
exit /b %RC%
