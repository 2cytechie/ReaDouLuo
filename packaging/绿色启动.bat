@echo off
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"
set "ROOT=%CD%"
set "PY=%~dp0python\python.exe"
set "LOG=%~dp0绿色启动.log"
set "PIP_LAST=%~dp0python\.pip_last.log"
set "DIAG_NET=%~dp0python\.net_diag.tmp"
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
set "BAD_PATH="
set "PIP_ATTEMPT_ARGS="

if not exist "%PY%" goto :fail_nopy
if exist "%CHROME_MARK%" set "REPLICA_DEFAULT_CHANNEL=chrome"

rem 检测目录是否含中文/空格（Windows 下可能引发部分依赖/浏览器异常）
for /f "usebackq delims=" %%B in (`powershell -NoProfile -Command "if ($env:ROOT -match '[^\x00-\x7F]' -or $env:ROOT -match ' ') { '1' } else { '0' }" 2^>nul`) do set "BAD_PATH=%%B"
if not "%BAD_PATH%"=="1" goto :path_done
call :say "[提示] 当前目录含中文或空格：%ROOT%"
call :say "       强烈建议换到纯英文无空格路径（例如 D:\ReaDouLuo）后重新解压运行，避免依赖/浏览器异常。"
:path_done

if not exist "%MARK%" goto :first_run
"%PY%" -c "import cv2, numpy, playwright, cryptography" >nul 2>>"%LOG%"
if errorlevel 1 goto :reinit
goto :launch

:reinit
call :log "检测到就绪标记但依赖不可用，重新初始化"
del /f /q "%MARK%" >nul 2>>"%LOG%"

:first_run
call :say "============================================"
call :say " 小瑞日常 绿色便携版 v1.19 - 首次初始化（全离线 wheel 优先，缺 wheel 才联网）"
call :say " 全部 Python 依赖优先离线安装；Chromium 仅首次需联网（有系统 Chrome 可跳过）"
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

call :say "[3/5] 安装 Python 依赖（优先 wheels 全离线安装，缺 wheel 才走镜像）..."
call :pip_install_deps
if errorlevel 1 goto :fail_pip
call :say "  校验授权验签依赖 cryptography ..."
"%PY%" -c "import cryptography; from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey; print('cryptography', cryptography.__version__)" >>"%LOG%" 2>&1
if errorlevel 1 goto :fail_crypto_import
"%PY%" -c "import cv2, numpy, playwright, cryptography" >>"%LOG%" 2>&1
if errorlevel 1 goto :fail_deps_import
"%PY%" -c "import webview; print('pywebview ok')" >>"%LOG%" 2>&1
if errorlevel 1 call :log "[提示] pywebview 导入失败，桌面壳将自动回退 app 窗口"
call :say "  依赖安装完成（全离线 wheel 安装成功，cryptography 授权验签可用）"

call :say "[4/5] 检查/安装 Chromium 浏览器（国内镜像→官方源→系统 Chrome）..."
call :pw_install
if errorlevel 1 goto :fail_pw
call :say "  浏览器准备完成"

call :say "[5/5] 写入就绪标记 ..."
> "%MARK%" echo green ready v1.19 %DATE% %TIME%
call :say "初始化完成，正在打开小瑞日常独立应用窗口 ..."
goto :launch

:launch
if exist "%CHROME_MARK%" set "REPLICA_DEFAULT_CHANNEL=chrome"
if exist "小瑞日常.exe" goto :launch_exe
if not exist "replica\gui\desktop.py" goto :launch_app
call :say "未找到桌面版 exe，使用 Python 启动桌面壳（原生窗口优先，失败回退无浏览器界面的独立窗口，不打开系统浏览器）..."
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

:check_wheel_inventory
if not exist "wheels\*.whl" (
  call :log "[离线清单] wheels 目录为空或缺失"
  call :say "  [离线清单] wheels 目录为空或缺失"
  exit /b 0
)
for /f %%C in ('dir /b "wheels\*.whl" 2^>nul ^| find /c /v ""') do (
  call :log "[离线清单] wheels 目录 wheel 数量：%%C"
  call :say "  [离线清单] wheels 目录 wheel 数量：%%C"
)
set "WHEEL_MISSING="
for %%P in (playwright pyee greenlet opencv_python numpy cryptography cffi pycparser pywebview pythonnet clr_loader proxy_tools bottle typing_extensions) do (
  dir /b "wheels\%%P-*.whl" >nul 2>nul
  if errorlevel 1 set "WHEEL_MISSING=!WHEEL_MISSING! %%P"
)
if defined WHEEL_MISSING (
  call :log "[离线清单] 缺少 wheel：!WHEEL_MISSING!"
  call :say "  [离线清单] 缺少 wheel：!WHEEL_MISSING!"
) else (
  call :log "[离线清单] 14 类核心依赖 wheel 均存在"
)
exit /b 0

:pip_install_deps
call :check_wheel_inventory
call :say "  [离线] 尝试使用 wheels 目录全离线安装（--no-index --find-links wheels）..."
set "PIP_ATTEMPT_ARGS=--no-index --find-links wheels --no-warn-script-location --disable-pip-version-check --timeout 60 --retries 1 -r requirements.txt"
call :run_pip "全离线 wheel 安装"
if not errorlevel 1 exit /b 0
call :say "  [离线] 全离线安装未成功，以下为缺失/不匹配 wheel 或环境问题 ..."
call :log "[离线] 全离线 wheel 安装失败，先尝试 cryptography 离线兜底，再走在线镜像"
if not exist "wheels\cryptography-*.whl" goto :pip_online
call :say "  [离线兜底] 尝试仅离线安装 cryptography ..."
set "PIP_ATTEMPT_ARGS=--no-index --find-links wheels --no-warn-script-location --disable-pip-version-check --timeout 60 --retries 1 cryptography"
call :run_pip "仅 cryptography 离线安装"
if errorlevel 1 goto :pip_crypto_failed
call :say "  cryptography 离线安装完成（其余依赖仍将走在线镜像）"
goto :pip_online
:pip_crypto_failed
call :log "cryptography 离线 wheel 安装失败，改走在线镜像"
:pip_online
call :say "  改为在线镜像安装（仅当离线 wheel 缺失或不适用时）..."
set "PIP_ATTEMPT_ARGS=-i %PIP_MIRROR_1% --trusted-host %PIP_HOST_1% --no-warn-script-location --disable-pip-version-check --timeout 60 --retries 2 -r requirements.txt"
call :run_pip "清华源安装"
if not errorlevel 1 exit /b 0
call :say "  清华源失败，尝试阿里云镜像 ..."
set "PIP_ATTEMPT_ARGS=-i %PIP_MIRROR_2% --trusted-host %PIP_HOST_2% --no-warn-script-location --disable-pip-version-check --timeout 60 --retries 2 -r requirements.txt"
call :run_pip "阿里云源安装"
if not errorlevel 1 exit /b 0
call :say "  阿里云源失败，尝试官方源 ..."
set "PIP_ATTEMPT_ARGS=--no-warn-script-location --disable-pip-version-check --timeout 60 --retries 2 -r requirements.txt"
call :run_pip "官方源安装"
if not errorlevel 1 exit /b 0
exit /b 1

:run_pip
set "PIP_LABEL=%~1"
call :log "[pip] 尝试：%PIP_LABEL%"
call :log "[pip] 命令：%PY% -m pip %PIP_ATTEMPT_ARGS%"
"%PY%" -m pip %PIP_ATTEMPT_ARGS% > "%PIP_LAST%" 2>&1
set "PIP_RC=%ERRORLEVEL%"
type "%PIP_LAST%" >> "%LOG%" 2>&1
if not "%PIP_RC%"=="0" (
  call :log "[pip] 失败（退出码 %PIP_RC%）：%PIP_LABEL%"
) else (
  call :log "[pip] 成功：%PIP_LABEL%"
)
exit /b %PIP_RC%

:print_last_error
if not exist "%PIP_LAST%" exit /b 0
echo.
echo -------------------- 最后一次 pip 输出末尾（最多 20 行）--------------------
powershell -NoProfile -ExecutionPolicy Bypass -Command "if (Test-Path -LiteralPath '%PIP_LAST%') { Get-Content -LiteralPath '%PIP_LAST%' -Tail 20 -Encoding UTF8 }" 2>nul
if errorlevel 1 echo （读取末尾失败，请直接打开 绿色启动.log 查看）
echo ----------------------------------------------------------------------------
exit /b 0

:diagnose_pip_failure
call :log "[诊断] 开始分析最后一次 pip 失败原因"
for %%V in (HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy) do (
  if defined %%V (
    call :log "[诊断] 检测到代理环境变量 %%V"
    call :say "  [诊断] 检测到代理环境变量 %%V（如无法联网可临时清空代理后重试）"
  )
)
powershell -NoProfile -Command "$k='HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings'; $p=Get-ItemProperty $k -ErrorAction SilentlyContinue; if($p.ProxyEnable -eq 1){ Write-Output ('[诊断] 系统代理已开启：' + $p.ProxyServer) } else { Write-Output '[诊断] 系统代理：未开启' }" > "%DIAG_NET%" 2>&1
if exist "%DIAG_NET%" (
  for /f "usebackq delims=" %%L in ("%DIAG_NET%") do (
    call :log "%%L"
    call :say "  %%L"
  )
  del /f /q "%DIAG_NET%" >nul 2>&1
)
if exist "%PIP_LAST%" (
  findstr /i /c:"CERTIFICATE_VERIFY_FAILED" /c:"certificate verify failed" /c:"SSLError" /c:"SSL:" /c:"TLS" /c:"truststore" /c:"cacert.pem" "%PIP_LAST%" >nul 2>nul
  if not errorlevel 1 (
    call :log "[诊断] 命中 SSL/证书错误关键词"
    call :say "  [诊断] SSL/证书校验失败：请校准系统时间、关闭代理/杀毒软件 HTTPS 扫描，或换网络后重试。"
  )
  findstr /i /c:"No matching distribution found" /c:"Could not find a version" /c:"not a supported wheel" "%PIP_LAST%" >nul 2>nul
  if not errorlevel 1 (
    call :log "[诊断] 命中 wheel 缺失/平台不匹配关键词"
    call :say "  [诊断] 离线 wheel 缺失或与当前 Python 平台不匹配：请确认使用完整 v1.19 包，并运行 诊断.bat 查看 wheel 清单。"
  )
  findstr /i /c:"Access is denied" /c:"Permission denied" /c:"WinError 5" /c:"[Errno 13]" "%PIP_LAST%" >nul 2>nul
  if not errorlevel 1 (
    call :log "[诊断] 命中写入权限错误关键词"
    call :say "  [诊断] 写入权限被拒绝：请勿解压到 Program Files 等受保护目录，或把目录加入杀毒软件信任区。"
  )
  findstr /i /c:"FileNotFoundError" /c:"No such file or directory" "%PIP_LAST%" >nul 2>nul
  if not errorlevel 1 (
    call :log "[诊断] 命中文件缺失关键词（可能被杀软拦截或包不完整）"
    call :say "  [诊断] 发现文件缺失：请把整个目录加入杀软信任区，或重新解压完整 v1.19 包。"
  )
)
if "%BAD_PATH%"=="1" (
  call :log "[诊断] 当前路径含中文或空格：%ROOT%"
  call :say "  [诊断] 路径含中文/空格：%ROOT% ；建议换到 D:\ReaDouLuo 后重试。"
)
exit /b 0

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
call :say "[失败] Python 依赖安装失败"
call :print_last_error
call :diagnose_pip_failure
call :say "请把 绿色启动.log 发给客服/维护者；如能运行，也请双击 诊断.bat 生成 诊断.txt 一并发送。"
if "%BAD_PATH%"=="1" call :say "路径提示：当前目录含中文/空格（%ROOT%），请换到 D:\ReaDouLuo 后重新解压运行。"
echo.
pause
exit /b 1

:fail_crypto_import
call :say "[失败] 授权验签依赖 cryptography 安装后仍无法导入"
call :print_last_error
call :say "请把 绿色启动.log 发给客服/维护者；并确认杀毒软件未拦截 python\Lib\site-packages\cryptography。"
echo.
pause
exit /b 1

:fail_deps_import
call :say "[失败] 依赖安装后 import 校验失败（cv2/numpy/playwright/cryptography 可能被杀毒软件拦截或安装不完整）"
call :print_last_error
call :say "请把 绿色启动.log 发给客服/维护者，并运行 诊断.bat 查看依赖版本与 wheel 清单。"
echo.
pause
exit /b 1

:fail_pw
call :say "[失败] Chromium 下载失败且未检测到系统 Chrome"
call :say "手动方案：安装 Google Chrome 后重跑本脚本（会自动改用系统 Chrome）；或手动执行：python\python.exe -m playwright install chromium"
call :say "请把 绿色启动.log 发给客服/维护者便于排查。"
echo.
pause
exit /b 1
