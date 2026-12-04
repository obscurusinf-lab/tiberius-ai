@echo off
chcp 65001 >nul
cd /d "%~dp0"
"C:\Python314\python.exe" install.py probe --dir "%~dp0..\studio-probe"
echo.
pause
