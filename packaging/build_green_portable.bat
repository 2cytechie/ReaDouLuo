@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0.."
set "PY_VER=3.12.10"
set "APP_VER=1.18"
set "EMBED_URL=https://www.python.org/ftp/python/%PY_VER%/python-%PY_VER%-embed-amd64.zip"
set "EMBED_URL_CN=https://npmmirror.com/mirrors/python/%PY_VER%/python-%PY_VER%-embed-amd64.zip"
set "PIP_MIRROR=https://pypi.tuna.tsinghua.edu.cn/simple"
set "STAGE=%CD%\绿色便携版"
set "ZIP_NAME=ReaDouLuo-green-v%APP_VER%.zip"
echo ============================================
echo  ReaDouLuo 绿色便携版 v%APP_VER% 生成脚本（Windows，全离线 wheel 约 95MB）
echo ============================================
if exist "%STAGE%" rmdir /s /q "%STAGE%"
mkdir "%STAGE%\python" >nul
mkdir "%STAGE%\wheels" >nul
echo [1/5] 下载 Windows 嵌入式 Python %PY_VER% ...
curl.exe -fL --retry 2 --connect-timeout 20 -o "%STAGE%\python_embed.zip" "%EMBED_URL%"
if not errorlevel 1 goto :embed_ok
echo 官方源失败，尝试 npmmirror 镜像 ...
curl.exe -fL --retry 2 --connect-timeout 20 -o "%STAGE%\python_embed.zip" "%EMBED_URL_CN%"
if not errorlevel 1 goto :embed_ok
powershell -NoProfile -ExecutionPolicy Bypass -Command "Invoke-WebRequest -Uri '%EMBED_URL_CN%' -OutFile '%STAGE%\python_embed.zip' -UseBasicParsing"
if not exist "%STAGE%\python_embed.zip" goto :fail
:embed_ok
powershell -NoProfile -Command "Expand-Archive -Path '%STAGE%\python_embed.zip' -DestinationPath '%STAGE%\python' -Force"
del /f /q "%STAGE%\python_embed.zip"
if not exist "%STAGE%\python\python.exe" goto :fail
echo [2/5] 下载全部 Windows 依赖 wheel（cp312/win_amd64 + 纯 Python）...
for %%P in (playwright==1.61.0 pyee==13.0.0 greenlet==3.5.3 typing_extensions==4.16.0 opencv-python==4.13.0.92 numpy==2.5.3 cryptography==49.0.0 cffi==2.0.0 pycparser==3.0 pywebview==6.2 pythonnet==3.0.5 bottle==0.13.4) do (
  call :dl_wheel "%%P"
  if errorlevel 1 goto :fail
)
call :dl_wheel "clr_loader==0.2.10"
if errorlevel 1 goto :fail
call :dl_wheel "pip"
if errorlevel 1 goto :fail
rem proxy_tools 在 PyPI 只有 sdist，用本地辅助脚本打纯 Python wheel（py3-none-any）
curl.exe -fL --retry 2 --connect-timeout 20 -o "%STAGE%\proxy_tools-0.1.0.tar.gz" "https://files.pythonhosted.org/packages/f2/cf/77d3e19b7fabd03895caca7857ef51e4c409e0ca6b37ee6e9f7daa50b642/proxy_tools-0.1.0.tar.gz"
if errorlevel 1 goto :fail
py -3 "packaging\make_proxy_tools_wheel.py" "%STAGE%\proxy_tools-0.1.0.tar.gz" "%STAGE%\wheels\proxy_tools-0.1.0-py3-none-any.whl"
if errorlevel 1 python "packaging\make_proxy_tools_wheel.py" "%STAGE%\proxy_tools-0.1.0.tar.gz" "%STAGE%\wheels\proxy_tools-0.1.0-py3-none-any.whl"
if errorlevel 1 goto :fail
del /f /q "%STAGE%\proxy_tools-0.1.0.tar.gz" >nul 2>&1
for %%P in (playwright pyee greenlet typing_extensions opencv_python numpy cryptography cffi pycparser pywebview pythonnet clr_loader proxy_tools bottle pip) do (
  dir /b "%STAGE%\wheels\%%P-*.whl" >nul 2>nul
  if errorlevel 1 goto :fail
)
echo [3/5] 修正 _pth 并离线安装 pip 到 site-packages ...
powershell -NoProfile -Command "$p='%STAGE%\python\python312._pth'; $c=Get-Content $p; $c=$c -replace '^#\s*import site','import site'; if($c -notcontains 'import site'){ $c += 'import site' }; if(-not ($c | Where-Object { $_ -eq 'Lib\site-packages' })){ $c += 'Lib\site-packages' }; if(-not ($c | Where-Object { $_ -eq '..' })){ $c += '..' }; Set-Content -Path $p -Value $c -Encoding ASCII"
if not exist "%STAGE%\python\Lib\site-packages" mkdir "%STAGE%\python\Lib\site-packages" >nul
copy /y "packaging\bootstrap_pip.py" "%STAGE%\bootstrap_pip.py" >nul
"%STAGE%\python\python.exe" "%STAGE%\bootstrap_pip.py" >> "%STAGE%\build.log" 2>&1
if errorlevel 1 goto :fail
if not exist "%STAGE%\python\Lib\site-packages\pip\_vendor\certifi\cacert.pem" goto :fail
echo [4/5] 复制源码/模板/脚本 ...
xcopy /e /i /y "replica" "%STAGE%\replica" >nul
if not exist "%STAGE%\replica\licensing\verify.py" goto :fail
if not exist "%STAGE%\replica\data\revocation.bin" goto :fail
xcopy /e /i /y "packaging" "%STAGE%\packaging" >nul
xcopy /e /i /y "docs" "%STAGE%\docs" >nul
xcopy /e /i /y "客户端" "%STAGE%\客户端" >nul
copy /y README.md requirements.txt "%STAGE%\" >nul
copy /y "packaging\绿色启动.bat" "%STAGE%\绿色启动.bat" >nul
copy /y "诊断.bat" "%STAGE%\诊断.bat" >nul
copy /y "启动控制台.bat" "%STAGE%\启动控制台.bat" >nul
rem 发行包排除签发端与私钥/台账/链接/日志；注意保留 pip 内置 CA 证书 pip\_vendor\certifi\cacert.pem（v1.17 误删导致 pip 全部 FileNotFoundError 的回归）
if exist "%STAGE%\tools" rmdir /s /q "%STAGE%\tools"
if exist "%STAGE%\tests" rmdir /s /q "%STAGE%\tests"
del /f /q "%STAGE%\链接*.txt" "%STAGE%\links*.txt" "%STAGE%\links.example.txt" "%STAGE%\*token*.txt" >nul 2>&1
del /f /q "%STAGE%\accounts.json" "%STAGE%\accounts.key" >nul 2>&1
for /r "%STAGE%" %%F in (license_ledger*.json licensegen*.py licensegen*.pem *.pem.enc *.log *.pyc) do @del /f /q "%%F" >nul 2>&1
powershell -NoProfile -ExecutionPolicy Bypass -Command "$root='%STAGE%'; Get-ChildItem -LiteralPath $root -Recurse -File -ErrorAction SilentlyContinue | Where-Object { ($_.Name -like '*.pem') -and ($_.FullName -notmatch '\\python\\Lib\\site-packages\\pip\\_vendor\\certifi\\cacert\.pem$') } | Remove-Item -Force -ErrorAction SilentlyContinue"
for /d /r "%STAGE%" %%D in (__pycache__) do @if exist "%%D" rmdir /s /q "%%D" >nul 2>&1
if exist "%STAGE%\tools" goto :fail
if exist "%STAGE%\links.example.txt" goto :fail
if exist "%STAGE%\accounts.json" goto :fail
if exist "%STAGE%\accounts.key" goto :fail
if not exist "%STAGE%\python\Lib\site-packages\pip\_vendor\certifi\cacert.pem" goto :fail
dir /s /b "%STAGE%\license_ledger*.json" >nul 2>nul
if not errorlevel 1 goto :fail
dir /s /b "%STAGE%\licensegen*.pem" >nul 2>nul
if not errorlevel 1 goto :fail
powershell -NoProfile -Command "$bad=Get-ChildItem -LiteralPath '%STAGE%' -Recurse -File -Include *.pem,*.pem.enc -ErrorAction SilentlyContinue | Where-Object { $_.FullName -notmatch '\\python\\Lib\\site-packages\\pip\\_vendor\\certifi\\cacert\.pem$' }; if($bad){ exit 0 } else { exit 1 }"
if not errorlevel 1 goto :fail
if exist "%STAGE%\build.log" del /f /q "%STAGE%\build.log"
echo [5/5] 生成绿色便携版 zip 与 sha256 ...
if exist "%CD%\%ZIP_NAME%" del /f /q "%CD%\%ZIP_NAME%"
powershell -NoProfile -Command "Compress-Archive -Path '%STAGE%\*' -DestinationPath '%CD%\%ZIP_NAME%' -Force"
if not exist "%CD%\%ZIP_NAME%" goto :fail
powershell -NoProfile -Command "(Get-FileHash '%CD%\%ZIP_NAME%' -Algorithm SHA256).Hash.ToLower() + '  %ZIP_NAME%' | Set-Content -Path '%CD%\%ZIP_NAME%.sha256' -Encoding ASCII"
echo 完成：%CD%\%ZIP_NAME%
echo 校验值：%CD%\%ZIP_NAME%.sha256
echo 说明：包内已含嵌入式 Python %PY_VER%、现代 pip（已预装到 site-packages，并附 wheels\pip-*.whl 兜底）、完整 Windows 离线 wheel 集（playwright/pyee/greenlet/opencv-python/numpy/cryptography/cffi/pycparser/pywebview/pythonnet/clr_loader/proxy_tools/bottle/typing_extensions）与 bootstrap_pip.py；
echo 首次运行 绿色启动.bat 先 --no-index --find-links wheels 全离线安装；只有缺 wheel 时才走在线镜像，并逐次记录 pip 日志与失败末尾。
pause
exit /b 0
:dl_wheel
set "PKG=%~1"
py -3 -m pip download --no-deps --only-binary=:all: --platform win_amd64 --python-version 3.12 --implementation cp --abi cp312 --abi abi3 --abi none -i "%PIP_MIRROR%" -d "%STAGE%\wheels" "%PKG%" >nul 2>&1
if not errorlevel 1 exit /b 0
python -m pip download --no-deps --only-binary=:all: --platform win_amd64 --python-version 3.12 --implementation cp --abi cp312 --abi abi3 --abi none -i "%PIP_MIRROR%" -d "%STAGE%\wheels" "%PKG%"
if errorlevel 1 exit /b 1
exit /b 0
:fail
echo [失败] 下载或生成失败，请检查网络/代理或本机 Python/pip。
pause
exit /b 1
