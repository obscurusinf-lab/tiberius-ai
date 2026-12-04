@echo off
chcp 65001 >nul
title Downloading FLUX.1 dev (17 GB) + FLUX.2 klein 4B (4.4 GB)
set M=%LOCALAPPDATA%\Comfy-Desktop\ComfyUI-Shared\models
set H=https://huggingface.co
if not exist "%M%\checkpoints" mkdir "%M%\checkpoints"
rem FLUX.2 klein 4B (Apache 2.0): модель fp8 + VAE FLUX.2; текстовый энкодер Qwen3-4B уже есть от Z-Image
call :get vae\flux2-vae.safetensors %H%/Comfy-Org/flux2-dev/resolve/main/split_files/vae/flux2-vae.safetensors
call :get diffusion_models\flux-2-klein-4b-fp8.safetensors %H%/black-forest-labs/FLUX.2-klein-4b-fp8/resolve/main/flux-2-klein-4b-fp8.safetensors
rem FLUX.1 dev (некоммерческая): один файл — модель fp8 + T5 + CLIP-L + VAE
call :get checkpoints\flux1-dev-fp8.safetensors %H%/Comfy-Org/flux1-dev/resolve/main/flux1-dev-fp8.safetensors
echo DONE > "%~dp0flux-done.txt"
echo ===== DONE =====
timeout /t 15
exit /b
:get
if exist "%M%\%1" ( echo already have %1 & exit /b )
:retry
curl.exe -L --fail -C - --retry 5 -o "%M%\%1.part" "%2"
if errorlevel 1 ( echo retrying in 5s... & timeout /t 5 >nul & goto retry )
move /y "%M%\%1.part" "%M%\%1" >nul
echo got %1
exit /b
