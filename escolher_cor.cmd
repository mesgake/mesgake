@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo.
echo  Escolha a cor do tema do Jarvis:
echo.
echo   1 - Azul (padrao)
echo   2 - Verde
echo   3 - Roxo
echo   4 - Vermelho
echo   5 - Laranja
echo   6 - Branco
echo.
set "op="
set /p op=Digite o numero e tecle Enter: 

set "ACC=#5fd3ff"
set "SOFT=#d6f5ff"
if "%op%"=="2" (set "ACC=#5fff9a" & set "SOFT=#d6ffe6")
if "%op%"=="3" (set "ACC=#b58cff" & set "SOFT=#ece0ff")
if "%op%"=="4" (set "ACC=#ff5f6d" & set "SOFT=#ffd6da")
if "%op%"=="5" (set "ACC=#ffb35f" & set "SOFT=#ffeccc")
if "%op%"=="6" (set "ACC=#e8f4ff" & set "SOFT=#ffffff")

> tema.json echo {"accent": "%ACC%", "soft": "%SOFT%"}
echo.
echo  Cor salva: %ACC%
echo  Reiniciando o Jarvis para aplicar...

call "%~dp0stop_jarvis.bat"
timeout /t 2 /nobreak >nul
start "" /min "%~dp0start_jarvis.bat"

echo  Pronto. O Jarvis esta voltando com a nova cor.
timeout /t 3 /nobreak >nul
endlocal
