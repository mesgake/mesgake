@echo off
powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-CimInstance Win32_Process | Where-Object { ($_.Name -eq 'python.exe' -or $_.Name -eq 'pythonw.exe') -and $_.CommandLine -match 'jarvis[.]py|jarvis_supervisor[.]py|xtts_worker[.]py|vision_worker[.]py|overlay[.]py|agent_overlay[.]py|pointer_overlay[.]py|phone_standby[.]py' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
taskkill /F /IM cloudflared.exe >nul 2>&1
echo Jarvis parado.
