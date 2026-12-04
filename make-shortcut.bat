@echo off
chcp 65001 >nul
rem Создаёт на рабочем столе ярлык «Тиберий» (окно-приложение tiberius_app.pyw) средствами самой Windows и запускает его
set PYW=C:\Python314\pythonw.exe
if not exist "%PYW%" ( echo Не нашёл %PYW% & pause & exit /b )
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$s=New-Object -ComObject WScript.Shell; $d=$s.SpecialFolders('Desktop'); $l=$s.CreateShortcut((Join-Path $d 'Тиберий.lnk'));" ^
  "$l.TargetPath='%PYW%'; $l.Arguments='\"%~dp0tiberius_app.pyw\"'; $l.WorkingDirectory='%~dp0'; $l.IconLocation='%~dp0web\tiberius.ico,0';" ^
  "$l.Description='Тиберий'; $l.Save(); Write-Host ('Ярлык: ' + (Join-Path $d 'Тиберий.lnk'))"
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$s=New-Object -ComObject WScript.Shell; $d=$s.SpecialFolders('Desktop'); $l=$s.CreateShortcut((Join-Path $d 'Тиберий - откатить.lnk'));" ^
  "$l.TargetPath='%~dp0rollback.bat'; $l.WorkingDirectory='%~dp0'; $l.IconLocation='%SystemRoot%\System32\shell32.dll,238';" ^
  "$l.Description='Вернуть прошлую рабочую версию Тиберия'; $l.Save(); Write-Host ('Ярлык: ' + (Join-Path $d 'Тиберий - откатить.lnk'))"
start "" "%PYW%" "%~dp0tiberius_app.pyw"
timeout /t 4 >nul
