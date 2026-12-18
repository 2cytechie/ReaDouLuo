@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0.."
set "PYTHONUTF8=1"
set "PYTHONPATH=%CD%"
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo [错误] 未找到 .venv，请先运行 install.bat
  pause
  exit /b 1
)
echo ============================================
echo  ReaDouLuo Windows 任务计划生成（schtasks）
echo ============================================
echo  用法：
echo    create_scheduled_task.bat                           读取 schedule.json 的时间点注册每日任务
echo    create_scheduled_task.bat --times 08:00,20:30      指定每日时间点
echo    create_scheduled_task.bat --remove                  删除对应任务计划
echo    create_scheduled_task.bat --times 08:00 --run-bat "D:\ReaDouLuo\run_scheduled.bat"
echo  任务将调用仓库根目录 run_scheduled.bat，日志/汇总写入 open_verify\scheduled 与 open_verify\daily_run_*
echo.
"%PY%" -m replica.scheduler --config "%CD%\schedule.json" schtasks --execute %*
set "RC=%ERRORLEVEL%"
echo.
pause
exit /b %RC%
