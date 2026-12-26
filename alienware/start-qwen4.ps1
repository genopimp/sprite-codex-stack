# Starts llama-server with Qwen4-35B-A3B UD-Q4_K_M (Unsloth) on http://127.0.0.1:8080
# llama.cpp b13548 (CUDA 12.4). Tuned with -b 2048 -ub 1024 and explicit VRAM headroom for Windows/VS Code.
# Also brings up Llama Core // Mission Control (D:\LLM\monitor\server.py on 127.0.0.1:8090) and its Edge HUD window.
$ErrorActionPreference = 'Stop'
$exe   = 'D:\LLM\llama-cpp\llama-server.exe'
$model = 'D:\LLM\models\Qwen4-35B-A3B\Qwen4-35B-A3B-UD-Q4_K_M-00001-of-00002.gguf'
$port  = 8080

function Test-LocalPort([int]$p) {
    $c = New-Object System.Net.Sockets.TcpClient
    try {
        $iar = $c.BeginConnect('127.0.0.1', $p, $null, $null)
        if ($iar.AsyncWaitHandle.WaitOne(500) -and $c.Connected) { return $true }
        return $false
    } catch { return $false } finally { $c.Close() }
}

function Start-LlamaMissionControl {
    # Never throws: a Mission Control problem must not stop llama-server from launching.
    $prevEAP = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $monPort = 8090
        if (Test-LocalPort $monPort) {
            Write-Host "Mission Control already running on http://127.0.0.1:$monPort"
        } else {
            $py = 'C:\Users\edwar\AppData\Local\Python\pythoncore-3.14-64\python.exe'
            $pyArgs = @('D:\LLM\monitor\server.py')
            if (-not (Test-Path $py)) {
                $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
                if ($pyLauncher) { $py = $pyLauncher.Source; $pyArgs = @('-3', 'D:\LLM\monitor\server.py') }
                else { $py = 'python' }
            }
            Start-Process -FilePath $py -ArgumentList $pyArgs -WorkingDirectory 'D:\LLM\monitor' -WindowStyle Hidden | Out-Null
            for ($i = 0; $i -lt 15; $i++) {
                Start-Sleep -Milliseconds 200
                if (Test-LocalPort $monPort) { break }
            }
            if (Test-LocalPort $monPort) { Write-Host "Mission Control started on http://127.0.0.1:$monPort" }
            else { Write-Host "Mission Control did not respond on port $monPort yet." }
        }

        $hud = Get-Process msedge -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowTitle -like '*LLAMA CORE*' }
        if ($hud) {
            Write-Host 'Mission Control HUD window is already open.'
        } else {
            $edge = $null
            $pf86 = [Environment]::GetEnvironmentVariable('ProgramFiles(x86)')
            $pf = [Environment]::GetEnvironmentVariable('ProgramFiles')
            foreach ($cand in @((Join-Path $pf86 'Microsoft\Edge\Application\msedge.exe'), (Join-Path $pf 'Microsoft\Edge\Application\msedge.exe'))) {
                if ($cand -and (Test-Path $cand)) { $edge = $cand; break }
            }
            if ($edge) {
                Start-Process -FilePath $edge -ArgumentList '--app=http://127.0.0.1:8090', '--window-size=1280,820' | Out-Null
            } else {
                Start-Process 'http://127.0.0.1:8090' | Out-Null
            }
            Write-Host 'Mission Control HUD window opened.'
        }
    } catch {
        Write-Host "Mission Control launch skipped: $($_.Exception.Message)"
    } finally {
        $ErrorActionPreference = $prevEAP
    }
}

$running = @(Get-Process llama-server -ErrorAction SilentlyContinue)
if ($running.Count -gt 0) {
    Write-Host ("llama-server is already running (PID {0}). Leaving it untouched." -f (($running | ForEach-Object { $_.Id }) -join ', '))
    Start-LlamaMissionControl
    exit 0
}
if (([System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners() | Where-Object { $_.Port -eq $port })) {
    Write-Host "Port $port is in use by another program; edit the port in this script."
    Start-LlamaMissionControl
    exit 1
}

$serverArgs = @(
    '-m', $model,
    '--mmproj', 'D:\LLM\models\Qwen4-35B-A3B\mmproj-F16.gguf',
    '--alias', 'qwen4-35b-a3b',
    '--host', '127.0.0.1', '--port', $port,
    '-ngl', '99',
    '--cpu-moe', '--moe-cache-mib', '2000', '--moe-cache-cpu-share', '0.00',
    '--load-mode', 'mmap', '--lazy-mode', 'on',
    '-ot', 'per_layer_token_embd=CPU',
    '-fa', 'on',
    '-c', '131072', '-ctk', 'q8_0', '-ctv', 'q4_0',
    '-b', '2048', '-ub', '1024',
    '-np', '1', '-t', '8', '-tb', '8',
    '--jinja',
    '--spec-type', 'draft-mtp', '--spec-draft-n-max', '4',
    '--temp', '1.0', '--top-p', '0.95', '--top-k', '20', '--min-p', '0.0'
)

# Bring up Mission Control first so the HUD shows STARTING while the model loads.
Start-LlamaMissionControl

$p = Start-Process -FilePath $exe -ArgumentList $serverArgs -WorkingDirectory 'D:\LLM\llama-cpp' -WindowStyle Hidden -RedirectStandardOutput 'D:\LLM\llama-server.out.log' -RedirectStandardError 'D:\LLM\llama-server.log' -PassThru
Write-Host "llama-server started (PID $($p.Id)). Waiting for it to load the model..."
for ($i = 0; $i -lt 300; $i++) {
    Start-Sleep 2
    if ($p.HasExited) { Write-Host "llama-server exited with code $($p.ExitCode). See D:\LLM\llama-server.log"; exit 1 }
    try {
        $r = Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:$port/health" -TimeoutSec 3
        if ($r.StatusCode -eq 200) { Write-Host "Ready: http://127.0.0.1:$port  (API: http://127.0.0.1:$port/v1)"; exit 0 }
    } catch { }
}
Write-Host 'Timed out waiting for llama-server. See D:\LLM\llama-server.log'
