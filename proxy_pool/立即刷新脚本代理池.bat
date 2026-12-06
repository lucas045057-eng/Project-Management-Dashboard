@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0\.."
set "PYTHONUTF8=1"
python "proxy_pool\sync_pool.py"
python "proxy_pool\sync_pool.py" --check
echo.
pause
