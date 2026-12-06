@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
python -c "import pathlib, subprocess, sys; ms = sorted(pathlib.Path('.').glob('0_*.py')); sys.exit(subprocess.run([sys.executable, str(ms[0]), *sys.argv[1:]]).returncode if ms else 1)" %*
set "EXIT_CODE=%errorlevel%"
echo.
pause
exit /b %EXIT_CODE%
