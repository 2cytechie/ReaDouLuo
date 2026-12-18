@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
set "OUT=%~dp0诊断.txt"
set "VENV_PY=%CD%\.venv\Scripts\python.exe"
set "DIAG_PY="
> "%OUT%" echo ============================================
>>"%OUT%" echo  ReaDouLuo 斗罗大陆日常助手 - 环境诊断
>>"%OUT%" echo  生成时间：%DATE% %TIME%
>>"%OUT%" echo  当前目录：%CD%
>>"%OUT%" echo ============================================
call :out ""
call :out "[1] 系统版本"
ver >>"%OUT%" 2>&1
powershell -NoProfile -Command "[Environment]::OSVersion.VersionString" >>"%OUT%" 2>&1
call :out ""
call :out "[2] Python / venv 状态"
where py >>"%OUT%" 2>&1
if errorlevel 1 call :out "py 启动器：未找到"
if not errorlevel 1 call :run_pw_check
if not defined DIAG_PY exit /b 0
"%DIAG_PY%" -c "from playwright.sync_api import sync_playwright; p=sync_playwright().start(); print('Chromium 可执行路径:', p.chromium.executable_path); p.stop()" >>"%OUT%" 2>&1
exit /b 0

:run_ver "py -3"
where python >>"%OUT%" 2>&1
if errorlevel 1 call :out "python 命令：未找到"
if not errorlevel 1 call :run_pw_check
if not defined DIAG_PY exit /b 0
"%DIAG_PY%" -c "from playwright.sync_api import sync_playwright; p=sync_playwright().start(); print('Chromium 可执行路径:', p.chromium.executable_path); p.stop()" >>"%OUT%" 2>&1
exit /b 0

:run_ver "python"
where py >>"%OUT%" 2>&1
if not errorlevel 1 call :run_pw_check
if not defined DIAG_PY exit /b 0
"%DIAG_PY%" -c "from playwright.sync_api import sync_playwright; p=sync_playwright().start(); print('Chromium 可执行路径:', p.chromium.executable_path); p.stop()" >>"%OUT%" 2>&1
exit /b 0

:run_ver "py"
if not exist "%VENV_PY%" goto :try_green_py
call :out "虚拟环境 .venv：存在"
set "DIAG_PY=%VENV_PY%"
goto :show_py_info
:try_green_py
call :out "虚拟环境 .venv：不存在（请先运行 install.bat）"
if exist "%CD%\python\python.exe" goto :green_py_ok
goto :sec3
:green_py_ok
call :out "绿色便携版嵌入式 Python：存在"
set "DIAG_PY=%CD%\python\python.exe"
:show_py_info
"%DIAG_PY%" --version >>"%OUT%" 2>&1
"%DIAG_PY%" -c "import sys,importlib.util as u; print('Python',sys.version.split()[0]); [print(m, (lambda mod: getattr(mod,'__version__','已安装'))(__import__(m)) if u.find_spec(m) else '未安装') for m in ('pip','playwright','cv2','numpy')]" >>"%OUT%" 2>&1
"%DIAG_PY%" -m pip --version >>"%OUT%" 2>&1
if errorlevel 1 call :out "pip：不可用"
:sec3
call :out ""
call :out "[3] Playwright Chromium / 系统 Chrome"
if exist "%LOCALAPPDATA%\ms-playwright" (
  call :out "Playwright 缓存目录：%LOCALAPPDATA%\ms-playwright"
  dir /b "%LOCALAPPDATA%\ms-playwright" >>"%OUT%" 2>&1
) else (
  call :out "Playwright 缓存目录：不存在（可能尚未安装 Chromium）"
)
call :run_pw_check
call :check_chrome
:after_venv
if not exist "客户端\config.json" call :out "客户端\config.json：缺失"
if exist "客户端\config.json" call :out "客户端\config.json：存在"
if exist "客户端\pic" (
  for /f %%C in ('dir /b "客户端\pic\*.bmp" 2^>nul ^| find /c /v ""') do call :out "客户端\pic 模板数量：%%C"
) else (
  call :out "客户端\pic：缺失"
)
if exist "链接.txt" call :out "链接.txt：存在"
if not exist "链接.txt" call :out "链接.txt：不存在（需自行创建并填写本人账号链接）"
if exist "install.log" call :out "install.log：存在（%CD%\install.log）"
if not exist "install.log" call :out "install.log：不存在"
call :out ""
call :out "[4] 端口占用（默认控制台端口 8760）"
netstat -ano | findstr ":8760 " >>"%OUT%" 2>&1
if errorlevel 1 call :out "netstat：未发现 8760 端口占用"
powershell -NoProfile -Command "try { Get-NetTCPConnection -LocalPort 8760 -ErrorAction Stop | Select-Object LocalAddress,LocalPort,State,OwningProcess | Format-Table -AutoSize | Out-String | Write-Output } catch { Write-Output '8760 端口未被占用' }" >>"%OUT%" 2>&1
call :out ""
>>"%OUT%" echo ============================================
>>"%OUT%" echo  诊断完成（可把本文件与 install.log 发给维护者）
>>"%OUT%" echo ============================================
echo.
echo 诊断完成，已生成：%OUT%
echo 请把 诊断.txt（以及 install.log）发给维护者排查。
echo.
pause
exit /b 0

:run_pw_check
if not defined DIAG_PY exit /b 0
"%DIAG_PY%" -c "from playwright.sync_api import sync_playwright; p=sync_playwright().start(); print('Chromium 可执行路径:', p.chromium.executable_path); p.stop()" >>"%OUT%" 2>&1
exit /b 0

:run_ver
set "C=%~1"
%C% --version >>"%OUT%" 2>&1
if errorlevel 1 call :out "  %C% 不可用"
exit /b 0

:check_chrome
set "CHROME_EXE="
if exist "%ProgramFiles%\Google\Chrome\Application\chrome.exe" set "CHROME_EXE=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
if exist "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe" set "CHROME_EXE=%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"
if exist "%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe" set "CHROME_EXE=%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"
if defined CHROME_EXE call :out "系统 Chrome：%CHROME_EXE%"
if not defined CHROME_EXE call :out "系统 Chrome：未检测到"
exit /b 0

:out
echo %~1
>>"%OUT%" echo %~1
exit /b 0
