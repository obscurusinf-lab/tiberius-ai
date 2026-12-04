@echo off
chcp 65001 >nul
title Downloading Qwen3.8-Flash-Next Coder (58 GB) + llama.cpp
set D=C:\AI\models\flash-next
set L=C:\AI\llama.cpp
set H=https://huggingface.co/ISTA-DASLab/Qwen3.8-Flash-Next-GSQ-RCO-Coder-GGUF/resolve/main/IQ1_M
set G=https://github.com/ggml-org/llama.cpp/releases/download/b12419
if not exist "%D%" mkdir "%D%"
if not exist "%L%" mkdir "%L%"
rem llama.cpp (CUDA 13.5, для RTX 50) — Ollama эту архитектуру может не знать
call :get "%L%\llama.zip" %G%/llama-b12419-bin-win-cuda-13.5-x64.zip
call :get "%L%\cudart.zip" %G%/cudart-llama-bin-win-cuda-13.5-x64.zip
if not exist "%L%\llama-server.exe" ( tar -xf "%L%\llama.zip" -C "%L%" & tar -xf "%L%\cudart.zip" -C "%L%" )
rem модель: 1-й файл (29.6 ГБ) держится в памяти, 2-й (28.8 ГБ, n-gram таблица) читается с диска
call :get "%D%\Qwen3.8-Flash-Next-GSQ-RCO-IQ1_M-00001-of-00002.gguf" %H%/Qwen3.8-Flash-Next-GSQ-RCO-IQ1_M-00001-of-00002.gguf
call :get "%D%\Qwen3.8-Flash-Next-GSQ-RCO-IQ1_M-00002-of-00002.gguf" %H%/Qwen3.8-Flash-Next-GSQ-RCO-IQ1_M-00002-of-00002.gguf
echo DONE > "%~dp0flash-done.txt"
echo ===== DONE =====
timeout /t 15
exit /b
:get
if exist %1 ( echo already have %~nx1 & exit /b )
:retry
curl.exe -L --fail -C - --retry 5 -o "%~1.part" "%2"
if errorlevel 1 ( echo retrying in 5s... & timeout /t 5 >nul & goto retry )
move /y "%~1.part" %1 >nul
echo got %~nx1
exit /b
