@echo off
setlocal
set "BASE=%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-CimInstance Win32_Process | Where-Object { ($_.Name -eq 'python.exe' -or $_.Name -eq 'pythonw.exe') -and $_.CommandLine -match 'jarvis[.]py|jarvis_supervisor[.]py|xtts_worker[.]py|vision_worker[.]py|overlay[.]py|pointer_overlay[.]py' } | Select-Object ProcessId,Name,CommandLine | Format-Table -AutoSize"
if exist "%BASE%logs\jarvis.log" (
    powershell -NoProfile -Command "Get-Content -LiteralPath '%BASE%logs\jarvis.log' -Tail 6 -Encoding UTF8"
) else (
    echo Nenhum log encontrado ainda.
)
pause
endlocal
