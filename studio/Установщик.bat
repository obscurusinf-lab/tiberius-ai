@echo off
chcp 65001 >nul
title Тиберий - установщик
cd /d "%~dp0"
set PY=
where py.exe >nul 2>&1 && set PY=py -3
if not defined PY if exist "C:\Python314\python.exe" set PY="C:\Python314\python.exe"
if not defined PY if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set PY="%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined PY (
  echo Python не найден — скачиваю Python 3.12...
  curl.exe -L --fail -o "%TEMP%\python-setup.exe" https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe || ( echo Не скачался Python. Поставь его с python.org и запусти снова. & pause & exit /b 1 )
  "%TEMP%\python-setup.exe" /quiet InstallAllUsers=0 PrependPath=1 Include_launcher=1
  set PY="%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
)
echo Открываю окно установщика...
%PY% install_gui.py
