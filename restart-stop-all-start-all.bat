@echo off
chcp 65001 >nul
title Tiberius - restart
cd /d "%~dp0"
rem Перезапуск как ярлыки «Тиберий - выключить» и «Тиберий - включить»: stop-all.bat, потом start-all.bat.
rem Имя файла со словом stop-all нарочно: stop-all.bat не убивает процессы, в командной строке которых есть "stop-all",
rem иначе он закрыл бы и это окно, не успев запустить Тиберия обратно.
call "%~dp0stop-all.bat"
call "%~dp0start-all.bat"
echo.
echo Тиберий запущен. Это окно можно закрыть.
pause
