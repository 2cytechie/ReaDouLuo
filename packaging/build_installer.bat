@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0.."
set "APP_VER=2.10.0"
set "ZIP_NAME=ReaDouLuo-green-v%APP_VER%.zip"
set "GREEN_DIR=dist\green"
set "OUT_NAME=小瑞日常-%APP_VER%-setup.exe"
echo ============================================
echo  小瑞日常 v%APP_VER% Windows 安装包构建（Inno Setup 6）
echo  输入：%ZIP_NAME%  输出：%OUT_NAME%
echo ============================================

where ISCC.exe >nul 2>nul
if errorlevel 1 goto :find_iscc
set "ISCC=ISCC.exe"
goto :have_iscc
:find_iscc
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if defined ISCC goto :have_iscc
echo [错误] 未找到 Inno Setup 6 的 ISCC.exe。
echo 请先安装 Inno Setup 6（https://jrsoftware.org/isdl.php），再重新运行本脚本。
pause
exit /b 1
:have_iscc
echo [1/3] 检查绿色包 %ZIP_NAME% ...
if exist "%ZIP_NAME%" goto :zip_ready
echo 未找到 %ZIP_NAME%，调用 packaging\build_green_portable.bat 生成 ...
call packaging\build_green_portable.bat
if not exist "%ZIP_NAME%" goto :fail
:zip_ready
if exist "%GREEN_DIR%" rmdir /s /q "%GREEN_DIR%"
mkdir "%GREEN_DIR%" >nul 2>nul
echo [2/3] 解压绿色包到 %GREEN_DIR% ...
powershell -NoProfile -ExecutionPolicy Bypass -Command "Expand-Archive -Path '%CD%\%ZIP_NAME%' -DestinationPath '%CD%\%GREEN_DIR%' -Force"
if not exist "%GREEN_DIR%\绿色启动.bat" goto :fail
if not exist "%GREEN_DIR%\python\python.exe" goto :fail
echo [3/3] 调用 Inno Setup 编译安装包 ...
"%ISCC%" "%CD%\packaging\installer.iss"
if errorlevel 1 goto :fail
if not exist "%CD%\%OUT_NAME%" goto :fail
powershell -NoProfile -Command "$h=(Get-FileHash '%CD%\%OUT_NAME%' -Algorithm SHA256).Hash.ToLower(); [IO.File]::WriteAllText('%CD%\%OUT_NAME%.sha256', $h + '  %OUT_NAME%' + [Environment]::NewLine, (New-Object Text.UTF8Encoding($false)))"
echo [完成] 安装包：%CD%\%OUT_NAME%
echo [完成] SHA256：%CD%\%OUT_NAME%.sha256
pause
exit /b 0
:fail
echo [失败] 安装包生成失败，请检查上方中文错误与 Inno Setup 日志。
pause
exit /b 1
