@echo off
chcp 65001 >nul
title Tiberius - brain Gemma
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
rem Возвращает мозг на Gemma (Ollama): пишет LLM_ENGINE=ollama в .env, закрывает llama-server и перезапускает Тиберия. Qwen4 не удаляет.
if exist ".venv\Scripts\python.exe" (set PY=.venv\Scripts\python.exe) else (set PY=C:\Python314\python.exe)
if not exist "%PY%" ( echo Не нашёл Python: %PY% & pause & exit /b 1 )
"%PY%" llm_switch.py gemma
set RC=%errorlevel%
if "%RC%"=="0" goto ok
if "%RC%"=="10" ( echo. & pause & exit /b 0 )
echo.
echo Не получилось. Покажи это окно Грогу или Клоду.
pause
exit /b 1
:ok
call "%~dp0llm-shortcuts.bat"
echo.
echo Перезапускаю Тиберия (откроется второе окно)...
start "Tiberius - restart" cmd /c "%~dp0restart-stop-all-start-all.bat"
timeout /t 3 >nul
