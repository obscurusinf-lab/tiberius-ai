@echo off
chcp 65001 >nul
rem Кладёт на рабочий стол два ярлыка: «Тиберий - голос GigaAM» и «Тиберий - голос Whisper». Можно запускать сколько угодно раз.
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$s=New-Object -ComObject WScript.Shell; $d=$s.SpecialFolders('Desktop');" ^
  "$l=$s.CreateShortcut((Join-Path $d 'Тиберий - голос GigaAM.lnk')); $l.TargetPath='%~dp0voice-gigaam.bat'; $l.WorkingDirectory='%~dp0'; $l.IconLocation='%SystemRoot%\System32\shell32.dll,168'; $l.Description='Распознавание речи: GigaAM (Сбер)'; $l.Save();" ^
  "$l=$s.CreateShortcut((Join-Path $d 'Тиберий - голос Whisper.lnk')); $l.TargetPath='%~dp0voice-whisper.bat'; $l.WorkingDirectory='%~dp0'; $l.IconLocation='%SystemRoot%\System32\shell32.dll,238'; $l.Description='Распознавание речи: Whisper (как раньше)'; $l.Save();" ^
  "Write-Host ('Ярлыки на рабочем столе: ' + $d)" 2>nul
exit /b 0
