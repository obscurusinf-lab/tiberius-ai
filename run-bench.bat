@echo off
chcp 65001 >nul
title Tiberius bench - test modeley (ne zakryvay)
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8
"C:\Python314\python.exe" test_bench.py %*
echo ===== TEST DONE =====
pause
