@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
python "launcher.py" %*
set "EXIT_CODE=%errorlevel%"
echo.
pause
exit /b %EXIT_CODE%
