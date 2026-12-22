@echo off
setlocal
set "BASE=%~dp0"
if exist "%BASE%tmp\game_mode_manual.flag" del /q "%BASE%tmp\game_mode_manual.flag"
if not exist "%BASE%.venv\Scripts\pythonw.exe" (
    echo Ambiente Python nao encontrado. Rode instalar.bat primeiro.
    pause
    exit /b 1
)
if exist "%LOCALAPPDATA%\Programs\Ollama\ollama app.exe" (
    tasklist /FI "IMAGENAME eq ollama app.exe" | find /I "ollama app.exe" >nul || start "" "%LOCALAPPDATA%\Programs\Ollama\ollama app.exe"
)
start "" "%BASE%.venv\Scripts\pythonw.exe" "%BASE%jarvis_supervisor.py"
endlocal
