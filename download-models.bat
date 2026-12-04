@echo off
chcp 65001 >nul
title Downloading Z-Image Turbo models
set M=%LOCALAPPDATA%\Comfy-Desktop\ComfyUI-Shared\models
set B=https://huggingface.co/Comfy-Org/Z-Image-Turbo/resolve/main/split_files
echo Downloading image models into %M%
echo You can close this window only after it says DONE.
echo.
call :get diffusion_models\z_image_turbo_nvfp4.safetensors diffusion_models/z_image_turbo_nvfp4.safetensors
call :get text_encoders\qwen_3_4b_fp8_mixed.safetensors text_encoders/qwen_3_4b_fp8_mixed.safetensors
echo.
echo DONE > "%~dp0download-done.txt"
echo ===== DONE =====
timeout /t 15
exit /b

:get
if exist "%M%\%1" ( echo already have %1 & exit /b )
:retry
curl.exe -L --fail -C - --retry 5 -o "%M%\%1.part" "%B%/%2"
if errorlevel 1 ( echo retrying in 5s... & timeout /t 5 >nul & goto retry )
move /y "%M%\%1.part" "%M%\%1" >nul
echo got %1
exit /b
