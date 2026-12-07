@echo off
chcp 65001 >nul
title Tiberius - voice Whisper
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
rem Возвращает распознавание речи на Whisper: пишет STT_ENGINE=whisper в .env и перезапускает Тиберия. GigaAM не удаляет.
if exist ".venv\Scripts\python.exe" (set PY=.venv\Scripts\python.exe) else (set PY=C:\Python314\python.exe)
if not exist "%PY%" ( echo Не нашёл Python: %PY% & pause & exit /b 1 )
"%PY%" stt_switch.py whisper
set RC=%errorlevel%
if "%RC%"=="0" goto ok
if "%RC%"=="10" ( echo. & pause & exit /b 0 )
echo.
echo Не получилось. Покажи это окно Грогу или Клоду.
pause
exit /b 1
:ok
call "%~dp0voice-shortcuts.bat"
echo.
echo Перезапускаю Тиберия (откроется второе окно)...
start "Tiberius - restart" cmd /c "%~dp0restart-stop-all-start-all.bat"
timeout /t 3 >nul
