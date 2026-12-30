# CyberRisk AI - one-click start on Windows (without Docker).
# Double-click start_windows.bat, or run:  powershell -ExecutionPolicy Bypass -File start_windows.ps1
# Options:  -WithN8n   also start n8n (needs: npm install -g n8n)
#           -Reinstall reinstall the Python libraries
param([switch]$WithN8n, [switch]$Reinstall)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root
Write-Host "=== CyberRisk AI - start ===" -ForegroundColor Cyan

# ---------------------------------------------------------------- 1. settings (.env)
$EnvFile = Join-Path $Root ".env"
if (-not (Test-Path $EnvFile)) {
    Write-Host "No .env file: creating one with a random API key." -ForegroundColor Yellow
    $key = -join ((48..57) + (65..90) + (97..122) | Get-Random -Count 40 | ForEach-Object { [char]$_ })
    $uiPassword = Read-Host "Choose the password of the web interface"
    @(
        "API_KEY=$key",
        "APP_PASSWORD=$uiPassword",
        "OLLAMA_URL=http://127.0.0.1:11434",
        "OLLAMA_MODEL=qwen2.5:3b",
        "OLLAMA_NUM_CTX=8192",
        "OLLAMA_TIMEOUT=1800",
        "OLLAMA_KEEP_ALIVE=30m",
        "MAX_UPLOAD_MB=25"
    ) | Set-Content -Encoding UTF8 $EnvFile
}
foreach ($line in Get-Content $EnvFile) {
    $t = $line.Trim()
    if ($t -eq "" -or $t.StartsWith("#") -or -not $t.Contains("=")) { continue }
    $name, $value = $t -split "=", 2
    Set-Item -Path "Env:$($name.Trim())" -Value $value.Trim()
}
# Docker values do not work without Docker: use the local addresses.
if ($env:OLLAMA_URL -like "*host.docker.internal*" -or -not $env:OLLAMA_URL) { $env:OLLAMA_URL = "http://127.0.0.1:11434" }
if (-not $env:OLLAMA_TIMEOUT) { $env:OLLAMA_TIMEOUT = "1800" }
$env:BACKEND_URL = "http://127.0.0.1:8000"
$env:N8N_WEBHOOK_URL = "http://127.0.0.1:5678/webhook/cyberrisk-assessment"
Write-Host "Model: $($env:OLLAMA_MODEL)   Ollama: $($env:OLLAMA_URL)"

# ---------------------------------------------------------------- 2. Python environment
$Venv = Join-Path $Root "backend\.venv"
$Py = Join-Path $Venv "Scripts\python.exe"
if (-not (Test-Path $Py)) {
    Write-Host "Creating the Python environment (first start only, a few minutes)..." -ForegroundColor Yellow
    py -3.11 -m venv $Venv
    if (-not (Test-Path $Py)) { python -m venv $Venv }
    $Reinstall = $true
}
if ($Reinstall) {
    & $Py -m pip install --upgrade pip
    & $Py -m pip install -r (Join-Path $Root "backend\requirements.txt") -r (Join-Path $Root "frontend\requirements.txt")
}

# ---------------------------------------------------------------- 3. checks
try {
    $tags = Invoke-RestMethod -Uri "$($env:OLLAMA_URL)/api/tags" -TimeoutSec 5
    $names = @($tags.models | ForEach-Object { $_.name })
    if ($names -notcontains $env:OLLAMA_MODEL) {
        Write-Host "The model $($env:OLLAMA_MODEL) is not installed. Run:  ollama pull $($env:OLLAMA_MODEL)" -ForegroundColor Red
    } else { Write-Host "Ollama OK, model $($env:OLLAMA_MODEL) available." -ForegroundColor Green }
} catch {
    Write-Host "Ollama is not reachable at $($env:OLLAMA_URL). Start the Ollama application first." -ForegroundColor Red
}

function Stop-Port([int]$Port, [string]$Label) {
    $c = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($c) {
        $p = Get-Process -Id $c.OwningProcess -ErrorAction SilentlyContinue
        Write-Host "Port $Port ($Label) is already used by '$($p.ProcessName)' (PID $($c.OwningProcess))." -ForegroundColor Yellow
        $answer = Read-Host "Stop it so that the new version starts? (Y/n)"
        if ($answer -eq "" -or $answer -match "^[yYoO]") {
            Stop-Process -Id $c.OwningProcess -Force
            Start-Sleep -Seconds 2
        } else { Write-Host "Kept. Warning: an old version may answer instead of the new one." -ForegroundColor Yellow }
    }
}
Stop-Port 8000 "backend"
Stop-Port 8501 "interface"

# ---------------------------------------------------------------- 4. start
$Activate = Join-Path $Venv "Scripts\Activate.ps1"
Start-Process powershell -ArgumentList "-NoExit", "-ExecutionPolicy", "Bypass", "-Command",
    "`$Host.UI.RawUI.WindowTitle='CyberRisk AI - backend'; Set-Location '$Root\backend'; & '$Activate'; uvicorn app.main:app --host 127.0.0.1 --port 8000"
Start-Sleep -Seconds 4
Start-Process powershell -ArgumentList "-NoExit", "-ExecutionPolicy", "Bypass", "-Command",
    "`$Host.UI.RawUI.WindowTitle='CyberRisk AI - interface'; Set-Location '$Root\frontend'; & '$Activate'; streamlit run app.py --server.address 127.0.0.1 --server.port 8501 --server.headless true"

if ($WithN8n) {
    if (Get-Command n8n -ErrorAction SilentlyContinue) {
        Stop-Port 5678 "n8n"
        $env:N8N_BLOCK_ENV_ACCESS_IN_NODE = "false"
        $env:CYBERRISK_API_KEY = $env:API_KEY
        Start-Process powershell -ArgumentList "-NoExit", "-Command", "`$Host.UI.RawUI.WindowTitle='CyberRisk AI - n8n'; n8n start"
    } else { Write-Host "n8n is not installed (npm install -g n8n). Started without n8n." -ForegroundColor Yellow }
}

# ---------------------------------------------------------------- 5. wait and open
$ok = $false
for ($i = 0; $i -lt 30; $i++) {
    try { $h = Invoke-RestMethod -Uri "http://127.0.0.1:8000/health" -TimeoutSec 2; $ok = $true; break } catch { Start-Sleep -Seconds 1 }
}
if ($ok) { Write-Host "Backend version $($h.version) is running." -ForegroundColor Green }
else { Write-Host "The backend did not answer: look at the 'CyberRisk AI - backend' window." -ForegroundColor Red }
Start-Sleep -Seconds 3
Start-Process "http://127.0.0.1:8501"
Write-Host "Interface: http://127.0.0.1:8501   API docs: http://127.0.0.1:8000/docs" -ForegroundColor Cyan
if ($WithN8n) { Write-Host "n8n: http://127.0.0.1:5678" -ForegroundColor Cyan }
Write-Host "To stop everything: stop_windows.bat"
