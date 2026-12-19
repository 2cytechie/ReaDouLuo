@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONPATH=%CD%"
set "APP_EXE=小瑞日常.exe"
set "PY=.venv\Scripts\python.exe"
if exist "%APP_EXE%" goto :launch_exe
if not exist "%PY%" goto :no_runtime
if not exist "replica\gui\desktop.py" goto :launch_app
echo ============================================
echo  小瑞日常 桌面控制台（原生桌面窗口优先）
echo  顺序：原生窗口（pywebview/WebView2）→ 独立窗口（Chromium --app，无浏览器界面）
echo  不可用时给出明确提示，不打开系统浏览器
echo  停止：关闭窗口即停止本地服务
echo ============================================
"%PY%" -m replica.gui --desktop %*
set "RC=%ERRORLEVEL%"
goto :after_launch
:launch_app
echo ============================================
echo  小瑞日常 桌面控制台（独立应用窗口）
echo  窗口：Chromium/Chrome app 模式（无地址栏/标签栏/工具栏；默认 1280×800 并记住位置）
echo  停止：在本窗口按 Ctrl+C，或直接关闭窗口
echo ============================================
"%PY%" -m replica.gui --app-shell %*
set "RC=%ERRORLEVEL%"
goto :after_launch
:launch_exe
echo [启动] 检测到桌面版 %APP_EXE%，正在打开原生桌面窗口...
start "" "%APP_EXE%" %*
exit /b 0
:no_runtime
echo [错误] 未找到 %APP_EXE% 或 .venv，请先双击 install.bat 安装依赖，或使用已打包的 %APP_EXE%。
pause
exit /b 1
:after_launch
if not "%RC%"=="0" (
  echo.
  echo 控制台已退出，退出码 %RC%
  pause
)
exit /b %RC%
