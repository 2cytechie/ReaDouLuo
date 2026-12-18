@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo [错误] 未找到 .venv，请先双击 install.bat 完成安装。
  pause
  exit /b 1
)
echo ============================================
echo  小瑞日常 原生桌面版构建（PyInstaller onedir，产出 小瑞日常.exe）
echo  提示：仅离线校验配置可执行 packaging\build_desktop.py --check-only
echo ============================================
"%PY%" "packaging\build_desktop.py" %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  echo [失败] 构建未完成，请检查上方中文错误信息（网络/依赖/权限/杀毒软件）。
  pause
  exit /b %RC%
)
echo.
echo [完成] Windows 产物：dist\小瑞日常\小瑞日常.exe（双击即起服务并开原生窗口，无命令行窗口）
echo 离线使用说明见 dist\小瑞日常\离线使用说明.txt 与 docs\14 第 16 节
pause
exit /b 0
