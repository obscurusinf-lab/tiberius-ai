@echo off
chcp 65001 >nul
title Tiberius - voice GigaAM
cd /d "%~dp0"
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
rem Включает распознавание речи GigaAM-v4: ставит её в окружение голоса, проверяет и только потом пишет STT_ENGINE=gigaam в .env.
rem Не вышло - .env не меняется. Назад: voice-whisper.bat. Логика - в stt_switch.py.
if exist ".venv\Scripts\python.exe" (set PY=.venv\Scripts\python.exe) else (set PY=C:\Python314\python.exe)
if not exist "%PY%" ( echo Не нашёл Python: %PY% & pause & exit /b 1 )
echo ================================================
echo  Включаю GigaAM (распознавание речи от Сбера)
echo  Нужен интернет, около 1-3 минут. Окно не закрывай.
echo ================================================
"%PY%" stt_switch.py gigaam
set RC=%errorlevel%
if "%RC%"=="0" goto ok
if "%RC%"=="10" ( echo. & pause & exit /b 0 )
echo.
echo Не получилось. Тиберий работает как раньше, на Whisper.
echo Покажи это окно Грогу или Клоду.
pause
exit /b 1
:ok
call "%~dp0voice-shortcuts.bat"
echo.
echo Перезапускаю Тиберия (откроется второе окно)...
start "Tiberius - restart" cmd /c "%~dp0restart-stop-all-start-all.bat"
timeout /t 3 >nul
