@echo off
chcp 65001 >nul
title Downloading voice: whisper.cpp + Piper + ffmpeg (~1.3 GB)
set V=C:\AI\voice
set T=%V%\tmp
if not exist "%T%" mkdir "%T%"
rem распознавание речи: whisper.cpp (CPU + OpenBLAS) и модель large-v3-turbo q8 (русский хорошо)
call :get "%T%\whisper.zip" https://github.com/ggml-org/whisper.cpp/releases/download/v1.8.2/whisper-blas-bin-x64.zip
if not exist "%V%\whisper" ( mkdir "%V%\whisper" & tar -xf "%T%\whisper.zip" -C "%V%\whisper" )
call :get "%V%\ggml-large-v3-turbo-q8_0.bin" https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo-q8_0.bin
rem синтез речи: Piper + русские голоса
call :get "%T%\piper.zip" https://github.com/rhasspy/piper/releases/download/2023.11.14-2/piper_windows_amd64.zip
if not exist "%V%\piper\piper.exe" tar -xf "%T%\piper.zip" -C "%V%"
set R=https://huggingface.co/rhasspy/piper-voices/resolve/main/ru/ru_RU
call :get "%V%\ru_RU-dmitri-medium.onnx" %R%/dmitri/medium/ru_RU-dmitri-medium.onnx
call :get "%V%\ru_RU-dmitri-medium.onnx.json" %R%/dmitri/medium/ru_RU-dmitri-medium.onnx.json
call :get "%V%\ru_RU-denis-medium.onnx" %R%/denis/medium/ru_RU-denis-medium.onnx
call :get "%V%\ru_RU-denis-medium.onnx.json" %R%/denis/medium/ru_RU-denis-medium.onnx.json
rem английский голос для тех, кто выбрал English (/lang en или LANG=en); другой — TTS_VOICE_EN в .env
set E=https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US
call :get "%V%\en_US-amy-medium.onnx" %E%/amy/medium/en_US-amy-medium.onnx
call :get "%V%\en_US-amy-medium.onnx.json" %E%/amy/medium/en_US-amy-medium.onnx.json
rem ffmpeg — перегонять голосовые Telegram (ogg) и айфона (m4a)
call :get "%T%\ffmpeg.zip" https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip
if not exist "%V%\ffmpeg.exe" ( tar -xf "%T%\ffmpeg.zip" -C "%T%" & for /r "%T%" %%f in (ffmpeg.exe) do if exist "%%f" copy /y "%%f" "%V%\ffmpeg.exe" >nul )
echo DONE > "%~dp0voice-done.txt"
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
