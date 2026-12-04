@echo off
chcp 65001 >nul
title Downloading Qwen Image 2.1 Turbo
set M=%LOCALAPPDATA%\Comfy-Desktop\ComfyUI-Shared\models
set B=https://huggingface.co/Comfy-Org/Qwen-Image-2.1/resolve/main
call :get vae\qwen_image_2.1_vae_bf16.safetensors vae/qwen_image_2.1_vae_bf16.safetensors
call :get text_encoders\qwen3vl_8b_int8_convrot.safetensors text_encoders/qwen3vl_8b_int8_convrot.safetensors
call :get diffusion_models\qwen_image_2.1_turbo_int8_convrot.safetensors diffusion_models/qwen_image_2.1_turbo_int8_convrot.safetensors
echo DONE > "%~dp0qwen-done.txt"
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
