@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

".venv\Scripts\python.exe" -X utf8 escolher_audio.py
if errorlevel 1 (
    echo.
    echo Algo deu errado ao escolher o audio.
    pause
    endlocal
    exit /b 1
)

call "%~dp0stop_jarvis.bat"
timeout /t 2 /nobreak >nul
start "" /min "%~dp0start_jarvis.bat"

echo Pronto. O Jarvis esta voltando com o audio escolhido.
timeout /t 3 /nobreak >nul
endlocal
