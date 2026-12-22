@echo off
chcp 65001 >nul
cd /d "%~dp0"
if "%1"=="" (set SEG=15) else (set SEG=%1)
".venv\Scripts\python.exe" mic_test.py %SEG%
echo.
pause
