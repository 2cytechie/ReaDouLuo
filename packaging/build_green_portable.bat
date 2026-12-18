@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0.."
set "PY_VER=3.12.10"
set "EMBED_URL=https://www.python.org/ftp/python/%PY_VER%/python-%PY_VER%-embed-amd64.zip"
set "GETPIP_URL=https://bootstrap.pypa.io/get-pip.py"
set "STAGE=%CD%\绿色便携版"
echo ============================================
echo  ReaDouLuo 绿色便携版生成脚本（Windows）
echo ============================================
if exist "%STAGE%" rmdir /s /q "%STAGE%"
mkdir "%STAGE%\python" >nul
echo [1/4] 下载 Windows 嵌入式 Python %PY_VER% ...
curl.exe -fL --retry 2 -o "%STAGE%\python_embed.zip" "%EMBED_URL%"
if errorlevel 1 powershell -NoProfile -ExecutionPolicy Bypass -Command "Invoke-WebRequest -Uri '%EMBED_URL%' -OutFile '%STAGE%\python_embed.zip' -UseBasicParsing"
if not exist "%STAGE%\python_embed.zip" goto :fail
powershell -NoProfile -Command "Expand-Archive -Path '%STAGE%\python_embed.zip' -DestinationPath '%STAGE%\python' -Force"
del /f /q "%STAGE%\python_embed.zip"
echo [2/4] 下载 get-pip.py ...
curl.exe -fL --retry 2 -o "%STAGE%\get-pip.py" "%GETPIP_URL%"
if errorlevel 1 powershell -NoProfile -ExecutionPolicy Bypass -Command "Invoke-WebRequest -Uri '%GETPIP_URL%' -OutFile '%STAGE%\get-pip.py' -UseBasicParsing"
if not exist "%STAGE%\get-pip.py" goto :fail
mkdir "%STAGE%\python\Lib\site-packages" >nul 2>nul
powershell -NoProfile -Command "$p='%STAGE%\python\python312._pth'; if(Test-Path $p){ $c=Get-Content $p; $c=$c -replace '^#\s*import site','import site'; if($c -notcontains 'Lib\site-packages'){ $c += 'Lib\site-packages' }; Set-Content -Path $p -Value $c -Encoding ASCII }"
echo [3/4] 复制源码/模板/脚本 ...
xcopy /e /i /y "replica" "%STAGE%\replica" >nul
xcopy /e /i /y "packaging" "%STAGE%\packaging" >nul
xcopy /e /i /y "docs" "%STAGE%\docs" >nul
xcopy /e /i /y "客户端" "%STAGE%\客户端" >nul
copy /y README.md requirements.txt links.example.txt "%STAGE%\" >nul
copy /y "packaging\绿色启动.bat" "%STAGE%\绿色启动.bat" >nul
copy /y "诊断.bat" "%STAGE%\诊断.bat" >nul
echo [4/4] 生成绿色便携版 zip ...
powershell -NoProfile -Command "Compress-Archive -Path '%STAGE%\*' -DestinationPath '%CD%\ReaDouLuo-绿色便携版.zip' -Force"
echo 完成：%CD%\ReaDouLuo-绿色便携版.zip
echo 说明：包内已含嵌入式 Python 与 get-pip；首次运行 绿色启动.bat 仍需联网安装依赖与 Chromium（约 200-300MB）。
pause
exit /b 0
:fail
echo [失败] 下载或生成失败，请检查网络/代理。
pause
exit /b 1
