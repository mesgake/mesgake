@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ==============================================
echo    JARVIS - INSTALACAO (Python 3.12)
echo ==============================================
echo.

where py >nul 2>nul
if %errorlevel%==0 (
    set "PYCMD=py -3.12"
) else (
    where python >nul 2>nul
    if errorlevel 1 (
        echo Python nao encontrado. Instale o Python 3.12 (python.org) e marque "Add to PATH".
        pause
        exit /b 1
    )
    set "PYCMD=python"
)

if not exist ".venv\Scripts\python.exe" (
    echo Criando ambiente virtual .venv ...
    %PYCMD% -m venv .venv
    if errorlevel 1 (
        echo Falha ao criar o .venv. Verifique a instalacao do Python 3.12.
        pause
        exit /b 1
    )
)

echo Atualizando pip ...
".venv\Scripts\python.exe" -m pip install --upgrade pip

echo.
echo Instalando dependencias (pode demorar varios minutos) ...
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo Falha ao instalar as dependencias.
    pause
    exit /b 1
)

echo.
echo Procurando GPU NVIDIA para instalar o PyTorch com CUDA (opcional) ...
nvidia-smi >nul 2>nul
if %errorlevel%==0 (
    ".venv\Scripts\python.exe" -m pip install torch==2.6.0 torchaudio --index-url https://download.pytorch.org/whl/cu124
) else (
    echo Nenhuma GPU NVIDIA detectada; o Jarvis vai usar o que conseguir na CPU (mais lento).
)

echo.
echo ==============================================
echo  Pronto!
echo  1) Escolha o microfone/alto-falante com escolher_audio.cmd
echo  2) Ajuste o config.json se quiser (voz, modelos do OpenCode etc.)
echo  3) Inicie com start_jarvis.bat e diga "Jarvis"
echo ==============================================
pause
endlocal
