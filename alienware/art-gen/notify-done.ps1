param(
  [string]$OutDir = "D:\LLM\art-gen\output",
  [string]$Status = "completed",
  [string]$Reason = "SDXL art batch finished"
)
$cfgPath = "D:\LLM\monitor\webhook.json"
if (-not (Test-Path $cfgPath)) { exit 0 }
$cfg = Get-Content $cfgPath -Raw | ConvertFrom-Json
$snapped = @(Get-ChildItem (Join-Path $OutDir "snapped") -Recurse -File -Filter "*.png" -ErrorAction SilentlyContinue).Count
$sheets = @(Get-ChildItem (Join-Path $OutDir "contact_sheets") -Recurse -File -Filter "*.png" -ErrorAction SilentlyContinue).Count
$llamaUp = [bool](Get-Process -Name "llama-server" -ErrorAction SilentlyContinue)

$payloadObj = [ordered]@{
  event = "art_batch_done"
  status = $Status
  reason = $Reason
  snapped_pngs = $snapped
  contact_sheets = $sheets
  out_dir = $OutDir
  llama_server_running = $llamaUp
  ts = [DateTimeOffset]::UtcNow.ToString("o")
}
$body = ($payloadObj | ConvertTo-Json -Compress)
$unix = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
$msg = "$unix.$body"

$hmac = New-Object System.Security.Cryptography.HMACSHA256
$hmac.Key = [Text.Encoding]::UTF8.GetBytes([string]$cfg.secret)
$hashBytes = $hmac.ComputeHash([Text.Encoding]::UTF8.GetBytes($msg))
$sigHex = ([BitConverter]::ToString($hashBytes) -replace '-', '').ToLowerInvariant()

$headerName = if ($cfg.signature_header) { [string]$cfg.signature_header } else { "X-Llama-Core-Signature" }
$headers = @{ $headerName = "t=$unix,v1=$sigHex" }

try {
  Invoke-RestMethod -Method Post -Uri $cfg.url -Headers $headers -ContentType "application/json" -Body $body -TimeoutSec 20 | Out-Null
} catch {
  Add-Content -Path "D:\LLM\art-gen\batch.err.log" -Value "Webhook notify failed: $($_.Exception.Message)"
}
