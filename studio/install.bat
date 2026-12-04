@echo off
chcp 65001 >nul
title Тиберий для студии - установка
cd /d "%~dp0"
rem Python нужен установщику и боту. Нет — ставлю официальный с python.org (для текущего пользователя, без прав администратора).
rem python.exe из WindowsApps — заглушка Магазина, её не берём; ищем py-лаунчер и обычные папки.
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
%PY% install.py %*
echo.
pause
