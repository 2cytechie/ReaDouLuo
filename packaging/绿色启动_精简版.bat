@echo off
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"
set "ROOT=%CD%"
set "LOG=%~dp0绿色启动.log"
set "MARK=%~dp0.venv\.slim_ready"
set "CHROME_MARK=%~dp0.use_system_chrome"
set "VENV_PY=%CD%\.venv\Scripts\python.exe"
set "PY_VER=3.12.10"
set "PY_URL=https://www.python.org/ftp/python/%PY_VER%/python-%PY_VER%-amd64.exe"
set "PIP_MIRROR_1=https://pypi.tuna.tsinghua.edu.cn/simple"
set "PIP_HOST_1=pypi.tuna.tsinghua.edu.cn"
set "PIP_MIRROR_2=https://mirrors.aliyun.com/pypi/simple/"
set "PIP_HOST_2=mirrors.aliyun.com"
set "PW_MIRROR=https://npmmirror.com/mirrors/playwright"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PIP_DISABLE_PIP_VERSION_CHECK=1"
set "PY_CMD="

if exist "%MARK%" goto :check_ready
goto :first_run

:check_ready
if not exist "%VENV_PY%" goto :reinit
"%VENV_PY%" -c "import cv2, numpy, playwright" >nul 2>>"%LOG%"
if not errorlevel 1 goto :launch
:reinit
call :log "检测到就绪标记但运行环境不可用，重新初始化"
if exist "%MARK%" del /f /q "%MARK%" >nul 2>>"%LOG%"

:first_run
call :say "============================================"
call :say " ReaDouLuo 精简绿色版 v1.5 - 首次初始化（需联网）"
call :say " 无预装 Python 时自动安装 Python 3.12，再装依赖与浏览器"
call :say " 目录：%ROOT%"
call :say " 若路径含中文/空格或启动异常，建议解压到 D:\ReaDouLuo 后重试"
call :say "============================================"
call :say "[1/6] 检测 Python 3.10 及以上版本 ..."
call :detect_python
if defined PY_CMD goto :python_ready
call :say "  未找到可用的 Python 3.10+，开始自动安装 Python %PY_VER% ..."
call :auto_install_python
if not defined PY_CMD goto :fail_python
:python_ready
call :say "  使用 Python：%PY_CMD%"

call :say "[2/6] 创建独立虚拟环境 .venv ..."
if not exist "%VENV_PY%" goto :make_venv
"%VENV_PY%" -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>>"%LOG%"
if not errorlevel 1 goto :venv_ok
call :log "已有 .venv 不可用，删除重建"
rmdir /s /q ".venv" >>"%LOG%" 2>&1
:make_venv
%PY_CMD% -m venv ".venv" >>"%LOG%" 2>&1
:venv_ok
if not exist "%VENV_PY%" goto :fail_venv
"%VENV_PY%" -m pip --version >nul 2>>"%LOG%"
if errorlevel 1 "%VENV_PY%" -m ensurepip --upgrade >>"%LOG%" 2>&1
"%VENV_PY%" -m pip --version >nul 2>>"%LOG%"
if errorlevel 1 goto :fail_pip
call :say "  虚拟环境就绪"

call :say "[3/6] 安装 Python 依赖（清华源→阿里云→官方源）..."
call :pip_install_deps
if errorlevel 1 goto :fail_pip
"%VENV_PY%" -c "import cv2, numpy, playwright" >>"%LOG%" 2>&1
if errorlevel 1 goto :fail_import
call :say "  依赖安装完成"

call :say "[4/6] 安装/检查 Chromium 浏览器（国内镜像→官方源→系统 Chrome）..."
call :pw_install
if errorlevel 1 goto :fail_pw
call :say "  浏览器准备完成"

call :say "[5/6] 写入就绪标记 ..."
> "%MARK%" echo slim ready v1.5 %DATE% %TIME%
call :say "  初始化完成"

call :say "[6/6] 启动控制台 ..."
goto :launch

:launch
if exist "%CHROME_MARK%" set "REPLICA_DEFAULT_CHANNEL=chrome"
"%VENV_PY%" -m replica.gui %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" goto :launch_fail
exit /b 0

:launch_fail
echo.
echo 控制台已退出，退出码 %RC%，详见 绿色启动.log
echo 可双击 诊断.bat 生成 诊断.txt 便于排查。
call :log "控制台退出，退出码 %RC%"
echo.
pause
exit /b %RC%

:say
echo %~1
call :log "%~1"
exit /b 0

:log
>>"%LOG%" echo [%DATE% %TIME%] %~1
exit /b 0

:detect_python
set "PY_CMD="
where py >nul 2>>"%LOG%"
if not errorlevel 1 call :try_py_cmd "py -3"
if defined PY_CMD goto :eof
where python >nul 2>>"%LOG%"
if not errorlevel 1 call :try_py_cmd "python"
if defined PY_CMD goto :eof
where py >nul 2>>"%LOG%"
if not errorlevel 1 call :try_py_cmd "py"
if defined PY_CMD goto :eof
call :try_py_file "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if defined PY_CMD goto :eof
call :try_py_file "%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if defined PY_CMD goto :eof
call :try_py_file "%ProgramFiles%\Python312\python.exe"
if defined PY_CMD goto :eof
call :try_py_file "%ProgramFiles%\Python313\python.exe"
goto :eof

:try_py_cmd
if defined PY_CMD exit /b 0
set "CAND=%~1"
%CAND% -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>>"%LOG%"
if errorlevel 1 (
  call :log "候选 %CAND% 不可用或版本低于 3.10"
  exit /b 0
)
for /f "usebackq delims=" %%V in (`%CAND% --version 2^>^&1`) do set "CAND_VER=%%V"
call :log "检测到可用 Python：%CAND% （%CAND_VER%）"
set "PY_CMD=%CAND%"
exit /b 0

:try_py_file
if defined PY_CMD exit /b 0
set "CAND_FILE=%~1"
if not exist "%CAND_FILE%" exit /b 0
"%CAND_FILE%" -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>>"%LOG%"
if errorlevel 1 exit /b 0
for /f "usebackq delims=" %%V in (`"%CAND_FILE%" --version 2^>^&1`) do set "CAND_VER=%%V"
call :log "检测到可用 Python：%CAND_FILE% （%CAND_VER%）"
set PY_CMD="%CAND_FILE%"
exit /b 0

:refresh_path
for /f "usebackq delims=" %%P in (`powershell -NoProfile -ExecutionPolicy Bypass -Command "[Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User')" 2^>nul`) do set "PATH=%%P;%PATH%"
set "PATH=%LOCALAPPDATA%\Programs\Python\Python312;%LOCALAPPDATA%\Programs\Python\Python312\Scripts;%ProgramFiles%\Python312;%ProgramFiles%\Python312\Scripts;%PATH%"
exit /b 0

:auto_install_python
call :say "  检查 winget ..."
where winget >nul 2>>"%LOG%"
if errorlevel 1 goto :download_python
call :say "  尝试 winget 静默安装 Python 3.12 ..."
winget install -e --id Python.Python.3.12 --silent --accept-package-agreements --accept-source-agreements --disable-interactivity >>"%LOG%" 2>&1
if errorlevel 1 goto :download_python
call :refresh_path
call :detect_python
if defined PY_CMD goto :eof
call :log "winget 执行后仍未检测到 Python 3.10+，改为官网安装包"

:download_python
call :say "  下载 Python %PY_VER% 官方安装包（python.org）..."
set "TMP_PY_DIR=%TEMP%\ReaDouLuo_py_install"
if not exist "%TMP_PY_DIR%" mkdir "%TMP_PY_DIR%" >nul 2>>"%LOG%"
set "INSTALLER=%TMP_PY_DIR%\python-%PY_VER%-amd64.exe"
call :download_file "%PY_URL%" "%INSTALLER%"
if errorlevel 1 goto :download_fail
set "INSTALLER_SIZE="
for %%A in ("%INSTALLER%") do set "INSTALLER_SIZE=%%~zA"
if not defined INSTALLER_SIZE goto :download_fail
if %INSTALLER_SIZE% LSS 10000000 goto :download_fail
call :say "  静默安装 Python（InstallAllUsers=0 PrependPath=1 Include_pip=1 Include_test=0）..."
start /wait "" "%INSTALLER%" /quiet InstallAllUsers=0 PrependPath=1 Include_pip=1 Include_test=0 >>"%LOG%" 2>&1
set "INST_RC=%ERRORLEVEL%"
call :log "Python 安装包返回退出码：%INST_RC%"
call :refresh_path
call :detect_python
if defined PY_CMD goto :eof
for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python312*") do if exist "%%~fD\python.exe" call :try_py_file "%%~fD\python.exe"
if defined PY_CMD goto :eof
call :log "官网安装包执行后仍无法定位 Python 3.12"
goto :eof

:download_fail
call :log "下载 Python 安装包失败：%PY_URL%"
goto :eof

:download_file
set "DL_URL=%~1"
set "DL_OUT=%~2"
if exist "%DL_OUT%" del /f /q "%DL_OUT%" >nul 2>>"%LOG%"
where curl.exe >nul 2>>"%LOG%"
if errorlevel 1 goto :download_ps
call :log "使用 curl 下载：%DL_URL%"
curl.exe -fL --retry 2 --connect-timeout 30 --max-time 300 -o "%DL_OUT%" "%DL_URL%" >>"%LOG%" 2>&1
if errorlevel 1 goto :download_ps
if not exist "%DL_OUT%" goto :download_ps
exit /b 0

:download_ps
where powershell >nul 2>>"%LOG%"
if errorlevel 1 exit /b 1
call :log "使用 PowerShell 下载：%DL_URL%"
powershell -NoProfile -ExecutionPolicy Bypass -Command "try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -Uri '%DL_URL%' -OutFile '%DL_OUT%' -UseBasicParsing; exit 0 } catch { Write-Output $_.Exception.Message; exit 1 }" >>"%LOG%" 2>&1
if errorlevel 1 exit /b 1
if not exist "%DL_OUT%" exit /b 1
exit /b 0

:pip_install_deps
"%VENV_PY%" -m pip install -i "%PIP_MIRROR_1%" --trusted-host "%PIP_HOST_1%" --no-warn-script-location --disable-pip-version-check --timeout 60 --retries 2 -r requirements.txt >>"%LOG%" 2>&1
if not errorlevel 1 exit /b 0
call :say "  清华源失败，尝试阿里云镜像 ..."
"%VENV_PY%" -m pip install -i "%PIP_MIRROR_2%" --trusted-host "%PIP_HOST_2%" --no-warn-script-location --disable-pip-version-check --timeout 60 --retries 2 -r requirements.txt >>"%LOG%" 2>&1
if not errorlevel 1 exit /b 0
call :say "  阿里云源失败，尝试官方源 ..."
"%VENV_PY%" -m pip install --no-warn-script-location --disable-pip-version-check --timeout 60 --retries 2 -r requirements.txt >>"%LOG%" 2>&1
if not errorlevel 1 exit /b 0
exit /b 1

:pw_install
set "PLAYWRIGHT_DOWNLOAD_HOST=%PW_MIRROR%"
set "PLAYWRIGHT_DOWNLOAD_CONNECTION_TIMEOUT=120000"
"%VENV_PY%" -m playwright install chromium >>"%LOG%" 2>&1
if errorlevel 1 goto :pw_official
call :pw_verify
if not errorlevel 1 exit /b 0
:pw_official
call :say "  镜像下载/校验未通过，尝试官方源 ..."
set "PLAYWRIGHT_DOWNLOAD_HOST="
"%VENV_PY%" -m playwright install chromium >>"%LOG%" 2>&1
if errorlevel 1 goto :pw_chrome_fallback
call :pw_verify
if not errorlevel 1 exit /b 0
:pw_chrome_fallback
call :check_chrome
if errorlevel 1 exit /b 1
call :say "  未下载 Chromium，改用系统 Chrome：%CHROME_EXE%"
call :log "写入系统 Chrome 标记，控制台默认浏览器通道=chrome"
> "%CHROME_MARK%" echo chrome
set "REPLICA_DEFAULT_CHANNEL=chrome"
exit /b 0

:pw_verify
"%VENV_PY%" -c "import os, sys; from playwright.sync_api import sync_playwright; p=sync_playwright().start(); e=p.chromium.executable_path; p.stop(); print('chromium:', e); sys.exit(0 if os.path.exists(e) else 1)" >>"%LOG%" 2>&1
if errorlevel 1 exit /b 1
exit /b 0

:check_chrome
set "CHROME_EXE="
if exist "%ProgramFiles%\Google\Chrome\Application\chrome.exe" set "CHROME_EXE=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
if exist "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe" set "CHROME_EXE=%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"
if exist "%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe" set "CHROME_EXE=%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"
if not defined CHROME_EXE exit /b 1
exit /b 0

:fail_python
call :say "[失败] 未找到 Python 3.10+，且自动安装失败"
call :say "手动方案：下载安装 Python %PY_VER%（勾选 Add python.exe to PATH）：%PY_URL ，安装后重跑本脚本。"
echo.
pause
exit /b 1

:fail_venv
call :say "[失败] 创建虚拟环境 .venv 失败"
call :say "手动方案：确认磁盘空间充足、目录可写、未被杀毒软件拦截；删除 .venv 后重跑。"
echo.
pause
exit /b 1

:fail_pip
call :say "[失败] pip 或 Python 依赖安装失败（可能网络/代理受阻）"
call :say "手动方案：检查网络后重跑；或手动执行：.venv\Scripts\python.exe -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt"
echo.
pause
exit /b 1

:fail_import
call :say "[失败] 依赖安装后 import 校验失败（cv2/numpy/playwright 可能被杀毒软件拦截）"
call :say "手动方案：把目录加入杀软信任后重跑，或运行 诊断.bat 查看详情。"
echo.
pause
exit /b 1

:fail_pw
call :say "[失败] Chromium 下载失败且未检测到系统 Chrome"
call :say "手动方案：安装 Google Chrome 后重跑本脚本（会自动改用系统 Chrome）；或手动执行：.venv\Scripts\python.exe -m playwright install chromium"
echo.
pause
exit /b 1
