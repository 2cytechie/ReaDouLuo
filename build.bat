@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"

echo ============================================
echo  ReaDouLuo 桌面版打包（PyInstaller onedir）
echo ============================================
echo.

set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo [错误] 未找到 .venv，请先双击 install.bat 完成安装。
  pause
  exit /b 1
)

"%PY%" -c "import PyInstaller" >nul 2>nul
if errorlevel 1 (
  echo [1/4] 安装打包工具 PyInstaller ...
  "%PY%" -m pip install "pyinstaller>=6"
  if errorlevel 1 goto :fail
) else (
  echo [1/4] 已安装 PyInstaller，跳过安装
)

echo [2/4] 清理旧构建产物 ...
if exist "build" rmdir /s /q "build"
if exist "dist\ReaDouLuo" rmdir /s /q "dist\ReaDouLuo"

echo [3/4] 打包 onedir 到 dist\ReaDouLuo ...
"%PY%" -m PyInstaller --noconfirm --clean "packaging\ReaDouLuoGUI.spec"
if errorlevel 1 goto :fail

if /i "%~1"=="bundle" (
  echo [4/4] 下载 Chromium 到 dist\ReaDouLuo\ms-playwright（便携内置浏览器版）...
  set "PLAYWRIGHT_BROWSERS_PATH=%CD%\dist\ReaDouLuo\ms-playwright"
  "%PY%" -m playwright install chromium
  if errorlevel 1 goto :fail
  (
    echo @echo off
    echo chcp 65001 ^>nul
    echo set "PLAYWRIGHT_BROWSERS_PATH=%%~dp0ms-playwright"
    echo start "" "%%~dp0ReaDouLuo.exe" %%*
  ) > "dist\ReaDouLuo\启动控制台.bat"
) else (
  echo [4/4] 未附带 Chromium（默认）：运行时使用系统 Chrome（界面选择 channel=chrome）或 Playwright 浏览器缓存
  echo       如需内置浏览器便携版：重新执行 build.bat bundle
)

echo [校验] 检查 dist\ReaDouLuo 结构并生成 SHA256SUMS.txt ...
"%PY%" "packaging\verify_dist.py" "dist\ReaDouLuo" --manifest
if errorlevel 1 goto :fail

echo.
echo [完成] 输出目录：dist\ReaDouLuo\
echo   1. 免安装 zip（需系统 Chrome）：把 dist\ReaDouLuo 整体压缩分发（含 SHA256SUMS.txt）
echo   2. 带浏览器便携版：build.bat bundle 后在 dist\ReaDouLuo 生成 ms-playwright 与 启动控制台.bat
echo   3. 首次运行把 链接.txt 放到 ReaDouLuo.exe 同目录，双击 ReaDouLuo.exe 自动打开控制台
echo   4. 详细离线说明见 dist\ReaDouLuo\离线使用说明.txt 与 docs\14 第 8.5 节
pause
exit /b 0

:fail
echo.
echo [失败] 打包未完成，请检查上方错误信息（网络/代理/权限/杀毒软件）。
pause
exit /b 1
