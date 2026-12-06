@echo off
setlocal enabledelayedexpansion
chcp 65001 >nul
cd /d "%~dp0"

if exist ".autofactory\updater\main.py" (
    where python >nul 2>nul
    if errorlevel 1 (
        echo [Error] 未检测到 Python，请先安装 Python 3.10+ 并勾选 "Add Python to PATH"！
        echo         下载地址: https://www.python.org/downloads/
        echo.
        pause
        exit /b 1
    )
    python -c "import httpx, cryptography" 2>nul || (
        echo [Setup] 首次运行，正在安装更新器基础依赖 ^(httpx, cryptography^)...
        python -m pip install httpx cryptography -q
    )
    python -u ".autofactory\updater\main.py" launch -- %*
    set "EXIT_CODE=%ERRORLEVEL%"
    echo.
    pause
    exit /b %EXIT_CODE%
)

if exist "updater.exe" (
    updater.exe launch %*
    set "EXIT_CODE=%ERRORLEVEL%"
    echo.
    pause
    exit /b %EXIT_CODE%
)

rem Development fallback (when updater is not present)
set "NODE="
for %%N in (node.exe) do if not "%%~$PATH:N"=="" set "NODE=%%~$PATH:N"
if "%NODE%"=="" (
  if exist "%ProgramFiles%\nodejs\node.exe" set "NODE=%ProgramFiles%\nodejs\node.exe"
)
if "%NODE%"=="" (
  for /d %%D in ("%USERPROFILE%\.workbuddy-ai\binaries\node\versions\*") do (
    if exist "%%D\node.exe" set "NODE=%%D\node.exe"
  )
)
if "%NODE%"=="" set "NODE=node"

"%NODE%" index.js %*
echo.
pause
