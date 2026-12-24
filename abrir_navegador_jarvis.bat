@echo off
rem Abre o Opera GX com a porta de controle 9222 para o Jarvis ler WhatsApp Web, Instagram Direct e Discord.
rem Se o Opera GX ja estiver aberto SEM essa porta, feche-o antes de rodar este atalho.
set "OPERA=%LOCALAPPDATA%\Programs\Opera GX\opera.exe"
if not exist "%OPERA%" set "OPERA=%LOCALAPPDATA%\Programs\Opera\opera.exe"
if not exist "%OPERA%" (
  echo Opera GX nao encontrado.
  pause
  exit /b 1
)
start "" "%OPERA%" --remote-debugging-port=9222 --remote-allow-origins=* --no-first-run
