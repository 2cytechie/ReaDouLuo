@echo off
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"
set "ROOT=%CD%"
set "PY=%~dp0python\python.exe"
set "LOG=%~dp0绿色启动.log"
set "MARK=%~dp0python\.green_ready"
set "CHROME_MARK=%~dp0.use_system_chrome"
set "PIP_MIRROR_1=https://pypi.tuna.tsinghua.edu.cn/simple"
set "PIP_HOST_1=pypi.tuna.tsinghua.edu.cn"
set "PIP_MIRROR_2=https://mirrors.aliyun.com/pypi/simple/"
set "PIP_HOST_2=mirrors.aliyun.com"
set "PW_MIRROR=https://npmmirror.com/mirrors/playwright"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PIP_DISABLE_PIP_VERSION_CHECK=1"

if not exist "%PY%" goto :fail_nopy
if exist "%CHROME_MARK%" set "REPLICA_DEFAULT_CHANNEL=chrome"

if not exist "%MARK%" goto :first_run
"%PY%" -c "import cv2, numpy, playwright, cryptography" >nul 2>>"%LOG%"
if errorlevel 1 goto :reinit
goto :launch

:reinit
call :log "检测到就绪标记但依赖不可用，重新初始化"
del /f /q "%MARK%" >nul 2>>"%LOG%"

:first_run
call :say "============================================"
call :say " 小瑞日常 绿色便携版 v1.17 - 首次初始化（cryptography 支持离线，其余需联网）"
call :say " 将安装 Python 依赖与浏览器，仅首次需要联网"
call :say " 目录：%ROOT%"
call :say " 若路径含中文/空格或启动异常，建议解压到 D:\ReaDouLuo 后重试"
call :say "============================================"
call :say "[1/5] 检查嵌入式 Python 与 site-packages ..."
"%PY%" -c "import sys; print(sys.version)" >>"%LOG%" 2>&1
if errorlevel 1 goto :fail_py_broken
if not exist "python\Lib\site-packages" mkdir "python\Lib\site-packages" >nul 2>>"%LOG%"
call :ensure_pth
call :check_site
if not errorlevel 1 goto :site_ok
call :ensure_pth
call :check_site
if errorlevel 1 goto :fail_pth
:site_ok
call :say "  嵌入式 Python 就绪"

call :say "[2/5] 检查 pip ..."
"%PY%" -m pip --version >>"%LOG%" 2>&1
if not errorlevel 1 goto :pip_ready
call :say "  包内 pip 未就绪，尝试用随包 pip wheel 离线引导 ..."
if exist "bootstrap_pip.py" "%PY%" "bootstrap_pip.py" >>"%LOG%" 2>&1
"%PY%" -m pip --version >>"%LOG%" 2>&1
if errorlevel 1 goto :fail_pip_bootstrap
:pip_ready
for /f "usebackq delims=" %%V in (`"%PY%" -m pip --version 2^>^&1`) do set "PIP_VER=%%V"
call :say "  pip 就绪：%PIP_VER%"

call :say "[3/5] 安装 Python 依赖（优先离线 wheel，其次清华源→阿里云→官方源）..."
call :pip_install_deps
if errorlevel 1 goto :fail_pip
call :say "  校验授权验签依赖 cryptography ..."
"%PY%" -c "import cryptography; from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey; print('cryptography', cryptography.__version__)" >>"%LOG%" 2>&1
if errorlevel 1 goto :fail_crypto_import
"%PY%" -c "import cv2, numpy, playwright, cryptography" >>"%LOG%" 2>&1
if errorlevel 1 goto :fail_deps_import
call :say "  依赖安装完成（cryptography 授权验签可用）"

call :say "[4/5] 检查/安装 Chromium 浏览器（国内镜像→官方源→系统 Chrome）..."
call :pw_install
if errorlevel 1 goto :fail_pw
call :say "  浏览器准备完成"

call :say "[5/5] 写入就绪标记 ..."
> "%MARK%" echo green ready v1.17 %DATE% %TIME%
call :say "初始化完成，正在打开小瑞日常独立应用窗口 ..."
goto :launch

:launch
if exist "%CHROME_MARK%" set "REPLICA_DEFAULT_CHANNEL=chrome"
if exist "小瑞日常.exe" goto :launch_exe
if not exist "replica\gui\desktop.py" goto :launch_app
call :say "未找到桌面版 exe，使用 Python 启动桌面壳（原生窗口优先，失败自动回退 app 窗口）..."
"%PY%" -c "import sys, runpy; sys.path.insert(0, r'.'); runpy.run_module('replica.gui', run_name='__main__', alter_sys=True)" --desktop %*
set "RC=%ERRORLEVEL%"
goto :launch_check

:launch_exe
call :say "检测到桌面版 小瑞日常.exe，默认启动原生桌面窗口 ..."
start "" "小瑞日常.exe" %*
exit /b 0

:launch_app
call :say "未找到桌面壳模块，回退独立 app 窗口 ..."
"%PY%" -c "import sys, runpy; sys.path.insert(0, r'.'); runpy.run_module('replica.gui', run_name='__main__', alter_sys=True)" --app-shell %*
set "RC=%ERRORLEVEL%"
goto :launch_check

:launch_check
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

:ensure_pth
if not exist "python\python312._pth" goto :ensure_pth_done
powershell -NoProfile -ExecutionPolicy Bypass -Command "$p='python\python312._pth'; $c=Get-Content $p; $c=$c -replace '^#\s*import site','import site'; if($c -notcontains 'import site'){ $c += 'import site' }; if(-not ($c | Where-Object { $_ -eq 'Lib\site-packages' })){ $c += 'Lib\site-packages' }; if(-not ($c | Where-Object { $_ -eq '..' })){ $c += '..' }; Set-Content -Path $p -Value $c -Encoding ASCII" >>"%LOG%" 2>&1
:ensure_pth_done
exit /b 0

:check_site
"%PY%" -c "import sys; ok=any(p.rstrip('\\').lower().endswith('site-packages') for p in sys.path); sys.exit(0 if ok else 1)" >>"%LOG%" 2>&1
if errorlevel 1 exit /b 1
exit /b 0

:pip_install_deps
if not exist "wheels\opencv_python-*.whl" goto :pip_crypto_offline
call :say "  检测到完整离线 wheel，优先离线安装 ..."
"%PY%" -m pip install --no-index --find-links "wheels" --no-warn-script-location --disable-pip-version-check --timeout 60 --retries 2 -r requirements.txt >>"%LOG%" 2>&1
if not errorlevel 1 exit /b 0
call :log "完整离线 wheel 安装失败，继续尝试 cryptography 离线兜底后改走在线镜像"
:pip_crypto_offline
if not exist "wheels\cryptography-*.whl" goto :pip_online
call :say "  检测到授权 cryptography 离线 wheel，优先离线安装 ..."
"%PY%" -m pip install --no-index --find-links "wheels" --no-warn-script-location --disable-pip-version-check --timeout 60 --retries 2 cryptography >>"%LOG%" 2>&1
if errorlevel 1 goto :pip_crypto_failed
call :say "  cryptography 离线安装完成"
goto :pip_online
:pip_crypto_failed
call :log "cryptography 离线 wheel 安装失败，改走在线镜像"
:pip_online
"%PY%" -m pip install -i "%PIP_MIRROR_1%" --trusted-host "%PIP_HOST_1%" --no-warn-script-location --disable-pip-version-check --timeout 60 --retries 2 -r requirements.txt >>"%LOG%" 2>&1
if not errorlevel 1 exit /b 0
call :say "  清华源失败，尝试阿里云镜像 ..."
"%PY%" -m pip install -i "%PIP_MIRROR_2%" --trusted-host "%PIP_HOST_2%" --no-warn-script-location --disable-pip-version-check --timeout 60 --retries 2 -r requirements.txt >>"%LOG%" 2>&1
if not errorlevel 1 exit /b 0
call :say "  阿里云源失败，尝试官方源 ..."
"%PY%" -m pip install --no-warn-script-location --disable-pip-version-check --timeout 60 --retries 2 -r requirements.txt >>"%LOG%" 2>&1
if not errorlevel 1 exit /b 0
exit /b 1

:pw_install
set "PLAYWRIGHT_DOWNLOAD_HOST=%PW_MIRROR%"
set "PLAYWRIGHT_DOWNLOAD_CONNECTION_TIMEOUT=120000"
"%PY%" -m playwright install chromium >>"%LOG%" 2>&1
if errorlevel 1 goto :pw_official
call :pw_verify
if not errorlevel 1 exit /b 0
:pw_official
call :say "  镜像下载/校验未通过，尝试官方源 ..."
set "PLAYWRIGHT_DOWNLOAD_HOST="
"%PY%" -m playwright install chromium >>"%LOG%" 2>&1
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
"%PY%" -c "import os, sys; from playwright.sync_api import sync_playwright; p=sync_playwright().start(); e=p.chromium.executable_path; p.stop(); print('chromium:', e); sys.exit(0 if os.path.exists(e) else 1)" >>"%LOG%" 2>&1
if errorlevel 1 exit /b 1
exit /b 0

:check_chrome
set "CHROME_EXE="
if exist "%ProgramFiles%\Google\Chrome\Application\chrome.exe" set "CHROME_EXE=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
if exist "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe" set "CHROME_EXE=%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"
if exist "%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe" set "CHROME_EXE=%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"
if not defined CHROME_EXE exit /b 1
exit /b 0

:fail_nopy
echo [错误] 未找到 python\python.exe，绿色便携版文件不完整，或被杀毒软件隔离。
echo 请重新解压完整 zip 到英文短路径（如 D:\ReaDouLuo），并把该目录加入杀毒软件信任区。
echo.
pause
exit /b 1

:fail_py_broken
call :say "[失败] 嵌入式 Python 无法运行（python\python.exe 可能被杀毒软件拦截或文件缺失）"
call :say "手动方案：把整个目录加入杀毒软件信任区后重新解压；或解压到 D:\ReaDouLuo 再试。"
echo.
pause
exit /b 1

:fail_pth
call :say "[失败] python\python312._pth 配置未生效，site-packages 未加入模块路径"
call :say "手动方案：用记事本打开 python\python312._pth，确保包含以下各行：python312.zip、.、Lib\site-packages、..、import site；保存后重跑本脚本。"
echo.
pause
exit /b 1

:fail_pip_bootstrap
call :say "[失败] pip 仍不可用（随包 wheels\pip-*.whl 可能缺失或被拦截）"
call :say "手动方案：确认 wheels 目录内有 pip-*.whl，并把目录加入杀软信任后重跑；日志：%LOG%"
echo.
pause
exit /b 1

:fail_pip
call :say "[失败] Python 依赖安装失败（可能网络/代理受阻）"
call :say "手动方案：检查网络后重跑；或手动执行：python\python.exe -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt"
echo.
pause
exit /b 1

:fail_crypto_import
call :say "[失败] 授权验签依赖 cryptography 安装后仍无法导入"
call :say "手动方案：重跑本脚本自动走离线 wheel/在线镜像安装；或手动执行：python\python.exe -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple cryptography"
echo.
pause
exit /b 1

:fail_deps_import
call :say "[失败] 依赖安装后 import 校验失败（cv2/numpy/playwright/cryptography 可能被杀毒软件拦截）"
call :say "手动方案：把目录加入杀软信任后重跑，或运行 诊断.bat 查看详情。"
echo.
pause
exit /b 1

:fail_pw
call :say "[失败] Chromium 下载失败且未检测到系统 Chrome"
call :say "手动方案：安装 Google Chrome 后重跑本脚本（会自动改用系统 Chrome）；或手动执行：python\python.exe -m playwright install chromium"
echo.
pause
exit /b 1
