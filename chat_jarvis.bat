@echo off
chcp 65001 >nul
title Jarvis - Chat no CMD
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -X utf8 "%~dp0jarvis_chat.py" %*
) else (
    python -X utf8 "%~dp0jarvis_chat.py" %*
)
if errorlevel 1 (
    echo.
    echo Nao foi possivel abrir o chat. Verifique se o Jarvis esta rodando ^(start_jarvis.bat^).
    pause
)
