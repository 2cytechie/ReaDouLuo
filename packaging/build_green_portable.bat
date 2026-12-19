@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0.."
set "PY_VER=3.12.10"
set "APP_VER=1.17"
set "EMBED_URL=https://www.python.org/ftp/python/%PY_VER%/python-%PY_VER%-embed-amd64.zip"
set "EMBED_URL_CN=https://npmmirror.com/mirrors/python/%PY_VER%/python-%PY_VER%-embed-amd64.zip"
set "PIP_MIRROR=https://pypi.tuna.tsinghua.edu.cn/simple"
set "STAGE=%CD%\绿色便携版"
set "ZIP_NAME=ReaDouLuo-green-v%APP_VER%.zip"
echo ============================================
echo  ReaDouLuo 绿色便携版 v%APP_VER% 生成脚本（Windows）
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
echo [2/5] 下载现代 pip wheel 与 cryptography Windows wheel（离线授权验签兜底）...
py -3 -m pip download --no-deps --only-binary=:all: -i "%PIP_MIRROR%" -d "%STAGE%\wheels" pip >nul 2>&1
if errorlevel 1 python -m pip download --no-deps --only-binary=:all: -i "%PIP_MIRROR%" -d "%STAGE%\wheels" pip
dir /b "%STAGE%\wheels\pip-*.whl" >nul 2>nul
if errorlevel 1 goto :fail
py -3 -m pip download --no-deps --only-binary=:all: --platform win_amd64 --python-version 3.12 --implementation cp --abi cp312 -i "%PIP_MIRROR%" -d "%STAGE%\wheels" "cryptography>=41.0"
if errorlevel 1 python -m pip download --no-deps --only-binary=:all: --platform win_amd64 --python-version 3.12 --implementation cp --abi cp312 -i "%PIP_MIRROR%" -d "%STAGE%\wheels" "cryptography>=41.0"
dir /b "%STAGE%\wheels\cryptography-*-win_amd64.whl" >nul 2>nul
if errorlevel 1 goto :fail
echo [3/5] 修正 _pth 并离线安装 pip 到 site-packages ...
powershell -NoProfile -Command "$p='%STAGE%\python\python312._pth'; $c=Get-Content $p; $c=$c -replace '^#\s*import site','import site'; if($c -notcontains 'import site'){ $c += 'import site' }; if(-not ($c | Where-Object { $_ -eq 'Lib\site-packages' })){ $c += 'Lib\site-packages' }; if(-not ($c | Where-Object { $_ -eq '..' })){ $c += '..' }; Set-Content -Path $p -Value $c -Encoding ASCII"
if not exist "%STAGE%\python\Lib\site-packages" mkdir "%STAGE%\python\Lib\site-packages" >nul
copy /y "packaging\bootstrap_pip.py" "%STAGE%\bootstrap_pip.py" >nul
"%STAGE%\python\python.exe" "%STAGE%\bootstrap_pip.py" >> "%STAGE%\build.log" 2>&1
if errorlevel 1 goto :fail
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
rem 发行包排除签发端与私钥/台账/链接/日志（授权模块只随包携带验证端、吊销列表与 cryptography 离线 wheel）
if exist "%STAGE%\tools" rmdir /s /q "%STAGE%\tools"
if exist "%STAGE%\tests" rmdir /s /q "%STAGE%\tests"
del /f /q "%STAGE%\链接*.txt" "%STAGE%\links*.txt" "%STAGE%\links.example.txt" "%STAGE%\*token*.txt" >nul 2>&1
del /f /q "%STAGE%\accounts.json" "%STAGE%\accounts.key" >nul 2>&1
for /r "%STAGE%" %%F in (*.pem *.pem.enc license_ledger*.json licensegen*.py *.log *.pyc) do @del /f /q "%%F" >nul 2>&1
for /d /r "%STAGE%" %%D in (__pycache__) do @if exist "%%D" rmdir /s /q "%%D" >nul 2>&1
dir /s /b "%STAGE%\*.pem" >nul 2>nul
if not errorlevel 1 goto :fail
dir /s /b "%STAGE%\*.pem.enc" >nul 2>nul
if not errorlevel 1 goto :fail
dir /s /b "%STAGE%\license_ledger*.json" >nul 2>nul
if not errorlevel 1 goto :fail
if exist "%STAGE%\tools" goto :fail
if exist "%STAGE%\links.example.txt" goto :fail
if exist "%STAGE%\build.log" del /f /q "%STAGE%\build.log"
echo [5/5] 生成绿色便携版 zip 与 sha256 ...
if exist "%CD%\%ZIP_NAME%" del /f /q "%CD%\%ZIP_NAME%"
powershell -NoProfile -Command "Compress-Archive -Path '%STAGE%\*' -DestinationPath '%CD%\%ZIP_NAME%' -Force"
if not exist "%CD%\%ZIP_NAME%" goto :fail
powershell -NoProfile -Command "(Get-FileHash '%CD%\%ZIP_NAME%' -Algorithm SHA256).Hash.ToLower() + '  %ZIP_NAME%' | Set-Content -Path '%CD%\%ZIP_NAME%.sha256' -Encoding ASCII"
echo 完成：%CD%\%ZIP_NAME%
echo 校验值：%CD%\%ZIP_NAME%.sha256
echo 说明：包内已含嵌入式 Python %PY_VER%、现代 pip（已预装到 site-packages，并附 wheels\pip-*.whl 兜底）、wheels\cryptography-*-win_amd64.whl（离线授权验签兜底）与 bootstrap_pip.py；
echo 首次运行 绿色启动.bat 优先离线安装 cryptography，其余依赖走镜像源（约 100MB）与 Chromium（约 150MB；有系统 Chrome 可跳过）。
pause
exit /b 0
:fail
echo [失败] 下载或生成失败，请检查网络/代理或本机 Python/pip。
pause
exit /b 1
