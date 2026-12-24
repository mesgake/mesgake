@echo off
rem Abre o QR Code do link atual da linha direta do Jarvis no celular.
setlocal
set "QR=%~dp0tmp\phone_qr.png"
if not exist "%QR%" (
  echo Aguardando o Jarvis gerar o link do celular...
  powershell -NoProfile -ExecutionPolicy Bypass -Command "for($i=0;$i -lt 50;$i++){ if(Test-Path '%QR%'){ break }; Start-Sleep -Milliseconds 400 }"
)
if exist "%QR%" (
  start "" "%QR%"
) else (
  echo QR ainda nao gerado. Veja tmp\phone_url.txt ou logs\phone.log
  pause
)
