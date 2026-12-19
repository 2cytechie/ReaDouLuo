@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"
set "OUT=%~dp0诊断.txt"
set "VENV_PY=%CD%\.venv\Scripts\python.exe"
set "GREEN_PY=%CD%\python\python.exe"
set "DIAG_PY="
> "%OUT%" echo ============================================
>>"%OUT%" echo  ReaDouLuo 斗罗大陆日常助手 - 环境诊断
>>"%OUT%" echo  生成时间：%DATE% %TIME%
>>"%OUT%" echo  当前目录：%CD%
>>"%OUT%" echo ============================================
call :blank
call :out "[1] 系统版本"
ver >>"%OUT%" 2>&1
powershell -NoProfile -Command "[Environment]::OSVersion.VersionString" >>"%OUT%" 2>&1
>>"%OUT%" echo 处理器架构：%PROCESSOR_ARCHITECTURE%
call :blank
call :out "[2] Python 启动器与命令"
where py >>"%OUT%" 2>&1
if errorlevel 1 call :out "  where py：未找到"
py -3 --version >>"%OUT%" 2>&1
if errorlevel 1 call :out "  py -3：不可用（启动器存在但可能未安装 Python 3.x）"
py --version >>"%OUT%" 2>&1
if errorlevel 1 call :out "  py：不可用"
call :out "  py -0p 已安装 Python 列表："
py -0p >>"%OUT%" 2>&1
if errorlevel 1 call :out "  py -0p：无输出或不可用"
where python >>"%OUT%" 2>&1
if errorlevel 1 call :out "  where python：未找到"
python --version >>"%OUT%" 2>&1
if errorlevel 1 call :out "  python 命令：不可用"
call :blank
call :out "[3] 虚拟环境 / 绿色便携版 Python 状态"
if exist "%VENV_PY%" goto :venv_ok
call :out "  .venv：不存在（源码包需先运行 install.bat）"
goto :check_green
:venv_ok
call :out "  .venv：存在"
set "DIAG_PY=%VENV_PY%"
:check_green
if exist "%GREEN_PY%" goto :green_ok
call :out "  绿色便携版嵌入式 Python：不存在"
goto :pth_check
:green_ok
call :out "  绿色便携版嵌入式 Python：存在"
if defined DIAG_PY goto :pth_check
set "DIAG_PY=%GREEN_PY%"
:pth_check
if not exist "python\python312._pth" goto :pth_done
call :out "  python\python312._pth 内容："
type "python\python312._pth" >>"%OUT%" 2>&1
:pth_done
if exist "python\Lib\site-packages\pip\__init__.py" call :out "  绿色版内置 pip：存在"
if not exist "python\Lib\site-packages\pip\__init__.py" call :out "  绿色版内置 pip：不存在"
if defined DIAG_PY goto :do_py_info
call :out "  未找到可用的 Python，跳过依赖版本检查"
goto :sec_pw
:do_py_info
call :out "  当前检查的 Python：%DIAG_PY%"
"%DIAG_PY%" --version >>"%OUT%" 2>&1
"%DIAG_PY%" -m pip --version >>"%OUT%" 2>&1
if errorlevel 1 call :out "  pip：不可用"
"%DIAG_PY%" -c "import sys, importlib.util as u; print('Python', sys.version.split()[0]); [print('  ' + m + ':', (getattr(__import__(m), '__version__', '已安装') if u.find_spec(m) else '未安装')) for m in ('pip', 'playwright', 'cv2', 'numpy', 'cryptography', 'webview')]" >>"%OUT%" 2>&1
if errorlevel 1 call :out "  依赖版本查询失败（模块导入异常）"
:sec_pw
call :blank
call :out "[4] Playwright Chromium / 系统 Chrome"
if not defined DIAG_PY goto :pw_done
"%DIAG_PY%" -c "import os; from playwright.sync_api import sync_playwright; p=sync_playwright().start(); e=p.chromium.executable_path; p.stop(); print('  Chromium 路径:', e); print('  文件是否存在:', os.path.exists(e))" >>"%OUT%" 2>&1
if errorlevel 1 call :out "  Playwright Chromium 检查失败（依赖未装或未下载 Chromium）"
:pw_done
if exist "%LOCALAPPDATA%\ms-playwright" goto :pw_cache_yes
call :out "  Playwright 缓存目录：不存在"
goto :pw_cache_done
:pw_cache_yes
call :out "  Playwright 缓存目录：%LOCALAPPDATA%\ms-playwright"
dir /b "%LOCALAPPDATA%\ms-playwright" >>"%OUT%" 2>&1
:pw_cache_done
call :check_chrome
call :blank
call :out "[5] 模板 / 配置 / 日志 / 端口"
if exist "客户端\config.json" call :out "  客户端\config.json：存在"
if not exist "客户端\config.json" call :out "  客户端\config.json：缺失"
if exist "客户端\pic" goto :pic_ok
call :out "  客户端\pic：缺失"
goto :pic_done
:pic_ok
for /f %%C in ('dir /b "客户端\pic\*.bmp" 2^>nul ^| find /c /v ""') do call :out "  客户端\pic 模板数量：%%C"
:pic_done
if exist "链接.txt" call :out "  链接.txt：存在（内容不会写入本文件）"
if not exist "链接.txt" call :out "  链接.txt：不存在（需自行创建并填写本人账号链接）"
if exist "install.log" call :out "  install.log：存在"
if not exist "install.log" call :out "  install.log：不存在"
if exist "绿色启动.log" call :out "  绿色启动.log：存在"
if not exist "绿色启动.log" call :out "  绿色启动.log：不存在"
if exist ".use_system_chrome" call :out "  浏览器通道标记：.use_system_chrome 存在（默认系统 Chrome）"
powershell -NoProfile -Command "if ((Get-Location).Path -match '[^\x00-\x7F]' -or (Get-Location).Path -match ' ') { Write-Output '  路径含中文或空格：是（建议换 D:\ReaDouLuo）' } else { Write-Output '  路径含中文或空格：否' }" >>"%OUT%" 2>&1
for %%V in (HTTP_PROXY HTTPS_PROXY ALL_PROXY http_proxy https_proxy all_proxy) do if defined %%V call :out "  代理环境变量：%%V 已设置"
powershell -NoProfile -Command "$k='HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings'; $p=Get-ItemProperty $k -ErrorAction SilentlyContinue; if($p.ProxyEnable -eq 1){ Write-Output ('  系统代理：已开启 ' + $p.ProxyServer) } else { Write-Output '  系统代理：未开启' }" >>"%OUT%" 2>&1
call :out "  [端口] 默认控制台端口 8760 占用情况："
netstat -ano | findstr ":8760 " >>"%OUT%" 2>&1
if errorlevel 1 call :out "  netstat：未发现 8760 端口占用"
powershell -NoProfile -Command "try { Get-NetTCPConnection -LocalPort 8760 -ErrorAction Stop | Select-Object LocalAddress,LocalPort,State,OwningProcess | Format-Table -AutoSize | Out-String | Write-Output } catch { Write-Output '8760 端口未被占用' }" >>"%OUT%" 2>&1
call :blank
call :out "[6] 精简 wheel 目录清单与关键依赖离线自检（大依赖首启走镜像）"
if exist "wheels" goto :wheels_yes
call :out "  wheels 目录：缺失"
goto :wheels_done
:wheels_yes
for /f %%C in ('dir /b "wheels\*.whl" 2^>nul ^| find /c /v ""') do call :out "  wheels 目录 wheel 数量：%%C"
call :out "  wheel 文件清单："
dir /b "wheels\*.whl" >>"%OUT%" 2>&1
for %%P in (pip cryptography cffi pycparser proxy_tools) do call :check_wheel_pat %%P
:wheels_done
call :out "  说明：v1.22 精简版 wheels 仅含关键小 wheel；playwright/opencv-python/numpy/pywebview/pythonnet 等大依赖首启联网从 阿里云→清华→官方 PyPI 安装"
if exist "python\Lib\site-packages\pip\_vendor\certifi\cacert.pem" call :out "  pip 内置 CA 证书 pip\_vendor\certifi\cacert.pem：存在"
if not exist "python\Lib\site-packages\pip\_vendor\certifi\cacert.pem" call :out "  [警告] pip 内置 CA 证书 pip\_vendor\certifi\cacert.pem：缺失（pip 任何安装都会 FileNotFoundError）"
if not exist "wheels" goto :offline_skip
if not defined DIAG_PY goto :offline_skip
call :out "  关键依赖离线解析自检（--dry-run --ignore-installed --no-index --find-links wheels --only-binary=:all: cryptography proxy_tools）："
"%DIAG_PY%" -m pip install --dry-run --ignore-installed --no-index --find-links "wheels" --only-binary=:all: cryptography proxy_tools >>"%OUT%" 2>&1
if errorlevel 1 goto :offline_fail
call :out "  关键依赖离线解析自检：通过（cryptography/cffi/pycparser/proxy_tools 可离线解析）"
goto :offline_done
:offline_fail
call :out "  关键依赖离线解析自检：失败（请查看上方 pip 输出与 wheel 清单，并运行 绿色启动.bat 查看窗口末尾报错）"
goto :offline_done
:offline_skip
call :out "  关键依赖离线解析自检：跳过（无 wheels 目录或无可用 Python）"
:offline_done
call :blank
>>"%OUT%" echo ============================================
>>"%OUT%" echo  诊断完成（可把本文件与 install.log / 绿色启动.log 发给维护者）
>>"%OUT%" echo ============================================
echo.
echo 诊断完成，已生成：%OUT%
echo 请把 诊断.txt（以及 install.log / 绿色启动.log）发给维护者排查。
echo.
pause
exit /b 0

:check_chrome
set "CHROME_EXE="
if exist "%ProgramFiles%\Google\Chrome\Application\chrome.exe" set "CHROME_EXE=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
if exist "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe" set "CHROME_EXE=%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"
if exist "%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe" set "CHROME_EXE=%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"
if defined CHROME_EXE call :out "  系统 Chrome：%CHROME_EXE%"
if not defined CHROME_EXE call :out "  系统 Chrome：未检测到"
exit /b 0

:check_wheel_pat
dir /b "wheels\%~1-*.whl" >nul 2>nul
if errorlevel 1 call :out "  [缺失] wheels\%~1-*.whl"
exit /b 0

:out
echo %~1
>>"%OUT%" echo %~1
exit /b 0

:blank
echo(
>>"%OUT%" echo(
exit /b 0
