@echo off
chcp 65001 >nul
title Tiberius - stopping
echo Выключаю Тиберия: бот, туннель, Comfy Desktop, Ollama...
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*duck-bot*' -and $_.CommandLine -notlike '*stop-all*' -and $_.ProcessId -ne $PID } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
taskkill /IM "Comfy Desktop.exe" /T /F >nul 2>&1
taskkill /IM "ollama app.exe" /T /F >nul 2>&1
taskkill /IM "ollama.exe" /T /F >nul 2>&1
echo Готово. Видеокарта свободна. Включить обратно - ярлык "Тиберий - включить".
timeout /t 5 >nul
