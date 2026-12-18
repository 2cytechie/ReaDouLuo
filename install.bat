@echo off
chcp 65001 >nul
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"
set "ROOT=%CD%"
set "LOG=%~dp0install.log"
set "PY_VER=3.12.10"
set "PY_URL=https://www.python.org/ftp/python/%PY_VER%/python-%PY_VER%-amd64.exe"
set "PIP_MIRROR_1=https://pypi.tuna.tsinghua.edu.cn/simple"
set "PIP_HOST_1=pypi.tuna.tsinghua.edu.cn"
set "PIP_MIRROR_2=https://mirrors.aliyun.com/pypi/simple/"
set "PIP_HOST_2=mirrors.aliyun.com"
set "PLAYWRIGHT_MIRROR=https://npmmirror.com/mirrors/playwright"
set "PY_CMD="
set "VENV_PY=%CD%\.venv\Scripts\python.exe"
> "%LOG%" echo [%DATE% %TIME%] ReaDouLuo 安装日志
call :say "============================================"
call :say " ReaDouLuo 斗罗大陆日常助手 - Windows 一键安装"
call :say "============================================"
call :say "安装目录：%ROOT%"
call :say "日志文件：%LOG%"
call :say ""

call :say "[步骤 1/6] 检测 Python 3.10 及以上版本 ..."
call :detect_python
if defined PY_CMD goto :python_ready
call :say "  未找到可用的 Python 3.10+，开始自动安装 Python %PY_VER% ..."
call :auto_install_python
if defined PY_CMD goto :python_ready
goto :fail_python

:python_ready
call :say "  已找到 Python：%PY_CMD%"
for /f "usebackq delims=" %%V in (`%PY_CMD% --version 2^>^&1`) do set "PY_VER_FOUND=%%V"
call :say "  版本：%PY_VER_FOUND%"

call :say ""
call :say "[步骤 2/6] 创建独立虚拟环境 .venv ..."
if exist "%VENV_PY%" (
  "%VENV_PY%" -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>>"%LOG%"
  if errorlevel 1 (
    call :log "已有 .venv 不可用，删除重建"
    rmdir /s /q ".venv" >>"%LOG%" 2>&1
  )
)
if not exist "%VENV_PY%" (
  call :say "  正在创建 .venv ..."
  %PY_CMD% -m venv ".venv" >>"%LOG%" 2>&1
  if errorlevel 1 goto :fail_venv
)
if not exist "%VENV_PY%" goto :fail_venv
call :say "  虚拟环境就绪：%VENV_PY%"

call :say ""
call :say "[步骤 3/6] 安装 Python 依赖（默认清华源，失败回退阿里云/官方源）..."
"%VENV_PY%" -m pip --version >nul 2>>"%LOG%"
if errorlevel 1 (
  call :say "  pip 不可用，尝试 ensurepip 修复 ..."
  "%VENV_PY%" -m ensurepip --upgrade >>"%LOG%" 2>&1
)
call :pip_install -r "requirements.txt"
if errorlevel 1 goto :fail_pip
call :say "  Python 依赖安装完成"

call :say ""
call :say "[步骤 4/6] 验证 Python 依赖 ..."
"%VENV_PY%" -c "import sys, cv2, numpy, playwright; print('Python', sys.version.split()[0], 'cv2', cv2.__version__, 'numpy', numpy.__version__)" >>"%LOG%" 2>&1
if errorlevel 1 goto :fail_verify
call :say "  依赖 import 验证通过"

call :say ""
call :say "[步骤 5/6] 安装 Chromium 浏览器（默认国内镜像，失败回退官方源/系统 Chrome）..."
set "PLAYWRIGHT_DOWNLOAD_HOST=%PLAYWRIGHT_MIRROR%"
set "PLAYWRIGHT_DOWNLOAD_CONNECTION_TIMEOUT=120000"
"%VENV_PY%" -m playwright install chromium >>"%LOG%" 2>&1
if not errorlevel 1 goto :pw_ok
call :say "  国内镜像下载 Chromium 失败，尝试官方源 ..."
set "PLAYWRIGHT_DOWNLOAD_HOST="
"%VENV_PY%" -m playwright install chromium >>"%LOG%" 2>&1
if not errorlevel 1 goto :pw_ok
call :say "  Chromium 下载失败，检测系统 Chrome ..."
call :check_chrome
if not errorlevel 1 goto :pw_system_chrome
goto :fail_pw

:pw_system_chrome
call :say "  检测到系统 Chrome：%CHROME_EXE%"
call :log "Chromium 下载失败，将改用系统 Chrome"
goto :pw_done

:pw_ok
call :say "  内置 Chromium 安装完成"
:pw_done
call :say "  浏览器准备完成"

call :say ""
call :say "[步骤 6/6] 最终检查 ..."
"%VENV_PY%" -c "import sys, cv2, numpy, playwright; print('verify ok')" >nul 2>>"%LOG%"
if errorlevel 1 goto :fail_verify
call :say "  最终检查通过"
call :say ""
call :say "============================================"
call :say " [完成] 安装成功！下一步："
call :say "   1. 双击 启动控制台.bat 打开本地网页控制台"
call :say "   2. 在界面顶部粘贴本人有权控制的账号直连链接并保存"
call :say "   3. 先点「试运行预览」确认步骤，再点「开始真实运行」"
call :say "   或：在 链接.txt 填写链接后双击 run.bat 运行 40 步日常"
call :say " 如遇问题请运行 诊断.bat 生成 诊断.txt 方便排查。"
call :say "============================================"
call :log "安装成功"
echo.
pause
exit /b 0

rem ================= 子程序 =================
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
if errorlevel 1 (
  call :log "winget 安装失败（退出码 !ERRORLEVEL!），改为官网安装包"
  goto :download_python
)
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

:pip_install
set "PIP_ARGS=%*"
call :say "  使用清华镜像安装依赖 ..."
"%VENV_PY%" -m pip install -i "%PIP_MIRROR_1%" --trusted-host "%PIP_HOST_1%" --timeout 60 --retries 2 %PIP_ARGS% >>"%LOG%" 2>&1
if not errorlevel 1 exit /b 0
call :say "  清华镜像失败，尝试阿里云镜像 ..."
"%VENV_PY%" -m pip install -i "%PIP_MIRROR_2%" --trusted-host "%PIP_HOST_2%" --timeout 60 --retries 2 %PIP_ARGS% >>"%LOG%" 2>&1
if not errorlevel 1 exit /b 0
call :say "  国内镜像失败，回退官方源 pypi.org ..."
"%VENV_PY%" -m pip install --timeout 60 --retries 2 %PIP_ARGS% >>"%LOG%" 2>&1
if not errorlevel 1 exit /b 0
exit /b 1

:check_chrome
set "CHROME_EXE="
if exist "%ProgramFiles%\Google\Chrome\Application\chrome.exe" set "CHROME_EXE=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
if exist "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe" set "CHROME_EXE=%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"
if exist "%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe" set "CHROME_EXE=%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"
if defined CHROME_EXE exit /b 0
exit /b 1

:fail_python
call :fail "未找到 Python 3.10+，且自动安装失败" "请手动下载安装 Python %PY_VER%（勾选 Add python.exe to PATH）：%PY_URL% ，安装后重开 install.bat；或使用绿色便携版"
goto :eof

:fail_venv
call :fail "创建虚拟环境 .venv 失败" "确认磁盘空间充足、目录可写、未被杀毒软件拦截；删除 .venv 后重试；也可手动执行：%PY_CMD% -m venv .venv"
goto :eof

:fail_pip
call :fail "Python 依赖安装失败（可能网络/代理受阻）" "检查网络或关闭代理后重试；手动执行：.venv\Scripts\python.exe -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt；详细日志见 install.log"
goto :eof

:fail_pw
call :fail "Chromium 浏览器安装失败，且未检测到系统 Chrome" "可手动执行：.venv\Scripts\python.exe -m playwright install chromium；或安装 Google Chrome 后在控制台选择「系统 Chrome」；详细日志见 install.log"
goto :eof

:fail_verify
call :fail "安装后依赖验证失败" "重新运行 install.bat；若仍失败，请运行 诊断.bat 并把 诊断.txt 与 install.log 发给维护者"
goto :eof

:fail
call :say ""
call :say "============================================"
call :say " [失败] %~1"
call :say " 手动方案：%~2"
call :say " 详细日志：%LOG%"
call :say " 请运行 诊断.bat 生成 诊断.txt 后排查。"
call :say "============================================"
call :log "安装失败：%~1；手动方案：%~2"
echo.
pause
exit /b 1
