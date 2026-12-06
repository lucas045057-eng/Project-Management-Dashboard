@echo off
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
python -c "import httpx, eth_account" 2>nul || (
    echo [Setup] Installing Python dependencies...
    python -m pip install -r requirements.txt -q
)
python main.py %*
echo.
pause
