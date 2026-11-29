@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Run setup.ps1 first. See README.md.
    exit /b 1
)
".venv\Scripts\python.exe" bot.py
set "ticketnest_exit=%errorlevel%"
if not "%ticketnest_exit%"=="0" pause
exit /b %ticketnest_exit%
