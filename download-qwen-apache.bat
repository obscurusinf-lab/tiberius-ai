@echo off
chcp 65001 >nul
title Qwen-Image 2512 + Edit 2511 (Apache 2.0) - ~54 GB
rem Коммерческая замена Qwen Image 2.1: рисование (2512) и правка фото (Edit 2511). Нужно ~54 ГБ на диске C:.
set M=%LOCALAPPDATA%\Comfy-Desktop\ComfyUI-Shared\models
set Q=https://huggingface.co/Comfy-Org/Qwen-Image_ComfyUI/resolve/main/split_files
set E=https://huggingface.co/Comfy-Org/Qwen-Image-Edit_ComfyUI/resolve/main/split_files
if not exist "%M%\loras" mkdir "%M%\loras"
call :get vae\qwen_image_vae.safetensors %Q%/vae/qwen_image_vae.safetensors
call :get loras\Wuli-Qwen-Image-2512-Turbo-LoRA-2steps-V1.0-bf16.safetensors https://huggingface.co/Wuli-art/Qwen-Image-2512-Turbo-LoRA-2-Steps/resolve/main/Wuli-Qwen-Image-2512-Turbo-LoRA-2steps-V1.0-bf16.safetensors
call :get loras\Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors https://huggingface.co/lightx2v/Qwen-Image-Edit-2511-Lightning/resolve/main/Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors
call :get text_encoders\qwen_2.5_vl_7b_fp8_scaled.safetensors %Q%/text_encoders/qwen_2.5_vl_7b_fp8_scaled.safetensors
call :get diffusion_models\qwen_image_2512_fp8_e4m3fn.safetensors %Q%/diffusion_models/qwen_image_2512_fp8_e4m3fn.safetensors
call :get diffusion_models\qwen_image_edit_2511_fp8mixed.safetensors %E%/diffusion_models/qwen_image_edit_2511_fp8mixed.safetensors
echo DONE > "%~dp0qwen-apache-done.txt"
echo ===== ГОТОВО — Тиберий подхватит модели сам =====
timeout /t 30
exit /b
:get
if exist "%M%\%1" ( echo уже есть %1 & exit /b )
:retry
curl.exe -L --fail -C - --retry 5 -o "%M%\%1.part" "%2"
if errorlevel 1 ( echo обрыв, повтор через 5 с... & timeout /t 5 >nul & goto retry )
move /y "%M%\%1.part" "%M%\%1" >nul
echo скачал %1
exit /b
