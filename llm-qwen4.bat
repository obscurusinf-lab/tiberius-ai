@echo off
chcp 65001 >nul
title Tiberius - brain Qwen4
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
rem Включает мозг Qwen4-35B-A3B (llama.cpp): один раз качает llama.cpp и модель (~32 ГБ), запускает сервер, проверяет ответ
rem и только потом пишет LLM_ENGINE=llamacpp в .env. Не вышло - .env не меняется. Назад: llm-gemma.bat. Логика - в llm_switch.py.
if exist ".venv\Scripts\python.exe" (set PY=.venv\Scripts\python.exe) else (set PY=C:\Python314\python.exe)
if not exist "%PY%" ( echo Не нашёл Python: %PY% & pause & exit /b 1 )
call "%~dp0llm-shortcuts.bat"
echo ================================================
echo  Включаю мозг Qwen4-35B-A3B (llama.cpp)
echo  Первый раз качается около 33 ГБ - это может занять час и больше.
echo  Обрыв не страшен: запусти ещё раз, докачает с места обрыва.
echo  Окно не закрывай.
echo ================================================
"%PY%" llm_switch.py qwen4
set RC=%errorlevel%
if "%RC%"=="0" goto ok
if "%RC%"=="10" ( echo. & pause & exit /b 0 )
echo.
echo Не получилось. Тиберий работает как раньше, на Gemma.
echo Покажи это окно Грогу или Клоду.
pause
exit /b 1
:ok
echo.
echo Перезапускаю Тиберия (откроется второе окно)...
start "Tiberius - restart" cmd /c "%~dp0restart-stop-all-start-all.bat"
timeout /t 3 >nul
