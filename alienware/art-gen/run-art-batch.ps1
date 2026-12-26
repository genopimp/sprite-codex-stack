# run-art-batch.ps1 - run the SDXL pixel-art batch baker in D:\LLM\art-gen.
# llama-server (Qwen4) holds ~11.4 GB of the 12 GB VRAM, so the baker refuses to
# start while it runs. Pass -SwapLlama to stop llama-server, bake, and restart it
# via D:\LLM\start-qwen4.ps1 afterwards (always, even if baking fails).
# Do NOT use -SwapLlama while Cline is mid-task: it would kill Qwen4 under Cline.
param(
    [string]$Manifest = 'D:\LLM\art-gen\manifest.json',
    [string]$Out = 'D:\LLM\art-gen\output',
    [switch]$DryRun,
    [switch]$SwapLlama,
    [switch]$Force,
    [switch]$NoResume,
    [switch]$SheetsOnly,
    [string]$Only = '',
    [int]$Variants = 0,
    [int]$Steps = 28,
    [double]$Guidance = 7.5,
    [double]$LoraScale = 1.2
)
$ErrorActionPreference = 'Stop'
$env:HF_HOME = 'D:\LLM\art-gen\hf-cache'
$env:U2NET_HOME = "D:\LLM\art-gen\u2net-cache"
$env:HF_HUB_OFFLINE = '1'
$env:HF_HUB_DISABLE_SYMLINKS_WARNING = '1'
$py = 'D:\LLM\art-gen\.venv\Scripts\python.exe'
$baker = 'D:\LLM\art-gen\bake_art.py'
$startLlama = 'D:\LLM\start-qwen4.ps1'

if (-not (Test-Path $Manifest) -and $Manifest -eq 'D:\LLM\art-gen\manifest.json' -and (Test-Path 'D:\LLM\art-gen\manifest.sample.json')) {
    Write-Host 'manifest.json not found; using manifest.sample.json'
    $Manifest = 'D:\LLM\art-gen\manifest.sample.json'
}

$bakeArgs = @($baker, '--manifest', $Manifest, '--out', $Out, '--steps', $Steps, '--guidance', $Guidance, '--lora-scale', $LoraScale)
if ($DryRun) { $bakeArgs += '--dry-run' }
if ($Force) { $bakeArgs += '--force' }
if ($NoResume) { $bakeArgs += '--no-resume' }
if ($SheetsOnly) { $bakeArgs += '--sheets-only' }
if ($Only) { $bakeArgs += @('--only', $Only) }
if ($Variants -gt 0) { $bakeArgs += @('--variants', $Variants) }

$stopped = @()
$code = 1
try {
    if ($SwapLlama -and -not $DryRun) {
        $running = @(Get-Process llama-server -ErrorAction SilentlyContinue)
        if ($running.Count -gt 0) {
            $stopped = @($running | ForEach-Object { $_.Id })
            Write-Host ("Stopping llama-server (PID {0}) to free the GPU for the art batch..." -f ($stopped -join ', '))
            $running | Stop-Process -Force
            $deadline = (Get-Date).AddSeconds(30)
            while ((Get-Process llama-server -ErrorAction SilentlyContinue) -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 500 }
            Start-Sleep -Seconds 2
        } else {
            Write-Host 'llama-server is not running; nothing to stop.'
        }
    }
    & $py @bakeArgs
    $code = $LASTEXITCODE
} finally {
    if ($stopped.Count -gt 0) {
        Write-Host 'Restarting llama-server via D:\LLM\start-qwen4.ps1 ...'
        & $startLlama
    }

    if (-not $DryRun -and (Test-Path "D:\LLM\art-gen\notify-done.ps1")) {
        & "D:\LLM\art-gen\notify-done.ps1" -OutDir $Out -Status "completed" -Reason "SDXL art batch finished"
    }}
exit $code


