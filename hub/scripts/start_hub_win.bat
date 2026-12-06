@echo off
chcp 65001 >nul
setlocal
set "SCRIPT_DIR=%~dp0"
for %%I in ("%SCRIPT_DIR%..") do set "HUB_DIR=%%~fI"
for %%I in ("%HUB_DIR%\..") do set "AF_ROOT=%%~fI"
if "%HUB_HOST%"=="" set "HUB_HOST=127.0.0.1"
if "%HUB_PORT%"=="" set "HUB_PORT=8765"
if "%AUTO_FACTORY_ROOT%"=="" set "AUTO_FACTORY_ROOT=%AF_ROOT%"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
cd /d "%HUB_DIR%"
if exist "%HUB_DIR%\.venv\Scripts\python.exe" (
    "%HUB_DIR%\.venv\Scripts\python.exe" -m uvicorn app.main:app --host %HUB_HOST% --port %HUB_PORT%
) else (
    python -m uvicorn app.main:app --host %HUB_HOST% --port %HUB_PORT%
)
if errorlevel 1 pause
