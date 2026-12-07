@echo off
chcp 65001 >nul
rem Кладёт на рабочий стол два ярлыка: «Тиберий - мозг Qwen4» и «Тиберий - мозг Gemma». Можно запускать сколько угодно раз.
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$s=New-Object -ComObject WScript.Shell; $d=$s.SpecialFolders('Desktop');" ^
  "$l=$s.CreateShortcut((Join-Path $d 'Тиберий - мозг Qwen4.lnk')); $l.TargetPath='%~dp0llm-qwen4.bat'; $l.WorkingDirectory='%~dp0'; $l.IconLocation='%SystemRoot%\System32\shell32.dll,12'; $l.Description='Мозг: Qwen4-35B-A3B через llama.cpp'; $l.Save();" ^
  "$l=$s.CreateShortcut((Join-Path $d 'Тиберий - мозг Gemma.lnk')); $l.TargetPath='%~dp0llm-gemma.bat'; $l.WorkingDirectory='%~dp0'; $l.IconLocation='%SystemRoot%\System32\shell32.dll,238'; $l.Description='Мозг: Gemma через Ollama (как раньше)'; $l.Save();" ^
  "Write-Host ('Ярлыки на рабочем столе: ' + $d)" 2>nul
exit /b 0
