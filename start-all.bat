@echo off
chcp 65001 >nul
title Tiberius - starting
echo Включаю Тиберия: Ollama и смотритель (бот, туннель; рисовалка поднимется по запросу)...
start "" "%LOCALAPPDATA%\Programs\Ollama\ollama app.exe"
call "%~dp0start.bat"
