# start-harness.ps1 - launch the Sprite-Codex harness UI on http://127.0.0.1:8095
# Usage:
#   .\start-harness.ps1              # start server + open browser
#   .\start-harness.ps1 -NoBrowser   # start server only
#   .\start-harness.ps1 -Port 8096   # custom port
param(
    [switch]$NoBrowser,
    [int]$Port = 8095,
    [string]$Host_ = "127.0.0.1"
)

$ErrorActionPreference = "Stop"
$Python = "D:\LLM\art-gen\.venv\Scripts\python.exe"
$Server = Join-Path $PSScriptRoot "server.py"

if (-not (Test-Path $Python)) {
    Write-Error "Python not found at $Python"
    exit 1
}
if (-not (Test-Path $Server)) {
    Write-Error "server.py not found at $Server"
    exit 1
}

$url = "http://${Host_}:${Port}"
Write-Host "Starting Sprite-Codex harness on $url ..." -ForegroundColor Cyan

if (-not $NoBrowser) {
    # open browser after a short delay to let the server bind
    Start-Job -ScriptBlock {
        param($u)
        Start-Sleep -Seconds 2
        Start-Process $u
    } -ArgumentList $url | Out-Null
}

try {
    & $Python $Server --host $Host_ --port $Port
} finally {
    Get-Job | Remove-Job -Force -ErrorAction SilentlyContinue
}