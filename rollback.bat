@echo off
chcp 65001 >nul
title Tiberius - rollback
cd /d "%~dp0"
"C:\Python314\python.exe" rollback.py
echo.
pause
