@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem Тиберия держит смотритель (supervisor.pyw, без окна): сам перезапускает бота и туннель, второй раз не запустится.
rem Раньше здесь был цикл с python bot.py — из-за него вместе со смотрителем работали два бота.
if exist ".venv\Scripts\pythonw.exe" (start "" ".venv\Scripts\pythonw.exe" supervisor.pyw) else (start "" "C:\Python314\pythonw.exe" supervisor.pyw)
echo Тиберий запущен в фоне. Это окно закроется само.
timeout /t 3 >nul
