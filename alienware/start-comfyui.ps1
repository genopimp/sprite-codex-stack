# Starts ComfyUI (FLUX.2 klein 4B) on http://127.0.0.1:8188
# Install: D:\LLM\ComfyUI  (git clone, venv at .venv, torch 2.14.1+cu130)
# --reserve-vram 1.5 keeps headroom so Windows WDDM does not spill VRAM into shared RAM.
$ErrorActionPreference = 'Stop'
$root = 'D:\LLM\ComfyUI'
$py = Join-Path $root '.venv\Scripts\python.exe'
Set-Location $root
& $py main.py --listen 127.0.0.1 --port 8188 --reserve-vram 1.5 @args
