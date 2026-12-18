@echo off
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"
set "ROOT=%CD%"
set "PY=%~dp0python\python.exe"
set "LOG=%~dp0绿色启动.log"
set "MARK=%~dp0python\.green_ready"
set "PIP_MIRROR_1=https://pypi.tuna.tsinghua.edu.cn/simple"
set "PIP_HOST_1=pypi.tuna.tsinghua.edu.cn"
set "PIP_MIRROR_2=https://mirrors.aliyun.com/pypi/simple/"
set "PIP_HOST_2=mirrors.aliyun.com"
set "PW_MIRROR=https://npmmirror.com/mirrors/playwright"
set "PYTHONUTF8=1"
set "PYTHONPATH=%ROOT%"
if not exist "%PY%" goto :fail_nopy
if exist "%MARK%" goto :launch
call :say "============================================"
call :say " ReaDouLuo 绿色便携版 - 首次初始化（需联网）"
call :say " 将安装 Python 依赖与浏览器，仅首次需要联网"
call :say "============================================"
call :say "[1/4] 启用嵌入式 Python 的 site-packages ..."
if not exist "python\Lib\site-packages" mkdir "python\Lib\site-packages" >nul 2>>"%LOG%"
if exist "python\python312._pth" (
  powershell -NoProfile -ExecutionPolicy Bypass -Command "$p='python\python312._pth'; $c=Get-Content $p; $c=$c -replace '^#\s*import site','import site'; if($c -notcontains 'Lib\site-packages'){ $c += 'Lib\site-packages' }; Set-Content -Path $p -Value $c -Encoding ASCII" >>"%LOG%" 2>&1
)
"%PY%" -c "import site" >>"%LOG%" 2>&1
if errorlevel 1 call :log "警告：import site 失败，pip 可能不可用"
call :say "[2/4] 准备 pip ..."
"%PY%" -m pip --version >nul 2>>"%LOG%"
if not errorlevel 1 goto :pip_ready
if not exist "get-pip.py" goto :fail_getpip
"%PY%" get-pip.py -i "%PIP_MIRROR_1%" --trusted-host "%PIP_HOST_1%" >>"%LOG%" 2>&1
if not errorlevel 1 goto :pip_ready
"%PY%" get-pip.py -i "%PIP_MIRROR_2%" --trusted-host "%PIP_HOST_2%" >>"%LOG%" 2>&1
if not errorlevel 1 goto :pip_ready
"%PY%" get-pip.py >>"%LOG%" 2>&1
if errorlevel 1 goto :fail_getpip
:pip_ready
call :say "  pip 就绪"
call :say "[3/4] 安装 Python 依赖（清华源→阿里云→官方源）..."
"%PY%" -m pip install -i "%PIP_MIRROR_1%" --trusted-host "%PIP_HOST_1%" --timeout 60 --retries 2 -r requirements.txt >>"%LOG%" 2>&1
if not errorlevel 1 goto :deps_ok
"%PY%" -m pip install -i "%PIP_MIRROR_2%" --trusted-host "%PIP_HOST_2%" --timeout 60 --retries 2 -r requirements.txt >>"%LOG%" 2>&1
if not errorlevel 1 goto :deps_ok
"%PY%" -m pip install --timeout 60 --retries 2 -r requirements.txt >>"%LOG%" 2>&1
if errorlevel 1 goto :fail_pip
:deps_ok
call :say "  依赖安装完成"
call :say "[4/4] 安装 Chromium 浏览器（国内镜像→官方源→系统 Chrome）..."
set "PLAYWRIGHT_DOWNLOAD_HOST=%PW_MIRROR%"
set "PLAYWRIGHT_DOWNLOAD_CONNECTION_TIMEOUT=120000"
"%PY%" -m playwright install chromium >>"%LOG%" 2>&1
if not errorlevel 1 goto :pw_ok
set "PLAYWRIGHT_DOWNLOAD_HOST="
"%PY%" -m playwright install chromium >>"%LOG%" 2>&1
if not errorlevel 1 goto :pw_ok
if exist "%ProgramFiles%\Google\Chrome\Application\chrome.exe" goto :pw_chrome
if exist "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe" goto :pw_chrome
if exist "%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe" goto :pw_chrome
goto :fail_pw
:pw_chrome
call :say "  未下载 Chromium，将使用系统 Chrome"
goto :pw_done
:pw_ok
call :say "  内置 Chromium 安装完成"
:pw_done
set "PLAYWRIGHT_DOWNLOAD_HOST="
> "%MARK%" echo green ready %DATE% %TIME%
call :say "初始化完成，启动控制台 ..."
:launch
"%PY%" -m replica.gui %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  echo 控制台已退出，退出码 %RC%，详见 绿色启动.log
  pause
)
exit /b %RC%

:say
echo %~1
>>"%LOG%" echo [%DATE% %TIME%] %~1
exit /b 0
:log
>>"%LOG%" echo [%DATE% %TIME%] %~1
exit /b 0
:fail_nopy
echo [错误] 未找到 python\python.exe，绿色便携版文件不完整，请重新解压完整 zip。
echo.
pause
exit /b 1
:fail_getpip
call :say "[失败] 安装 pip 失败（可能网络/代理受阻）"
call :say "手动方案：把 get-pip.py 放到本目录后重跑；或用系统 Chrome 并检查网络。日志：%LOG%"
echo.
pause
exit /b 1
:fail_pip
call :say "[失败] Python 依赖安装失败（可能网络/代理受阻）"
call :say "手动方案：检查网络后重试；或手动执行 python\python.exe -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt"
echo.
pause
exit /b 1
:fail_pw
call :say "[失败] Chromium 下载失败且未检测到系统 Chrome"
call :say "手动方案：安装 Google Chrome 后重试，或手动执行 python\python.exe -m playwright install chromium（日志：%LOG%）"
echo.
pause
exit /b 1
