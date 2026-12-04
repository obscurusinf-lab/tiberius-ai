@echo off
chcp 65001 >nul
title Tiberius tunnel - phone access (do not close)
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
:loop
"C:\Python314\python.exe" tunnel.py
echo Tunnel stopped, restart in 10s...
timeout /t 10 >nul
goto loop
