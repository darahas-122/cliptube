$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"

if (-not (Test-Path $VenvPython)) {
    Write-Host "Creating virtual environment..." -ForegroundColor Cyan
    if (Get-Command py -ErrorAction SilentlyContinue) {
        py -3.12 -m venv (Join-Path $ProjectRoot ".venv")
        if ($LASTEXITCODE -ne 0) { py -3 -m venv (Join-Path $ProjectRoot ".venv") }
    } else {
        python -m venv (Join-Path $ProjectRoot ".venv")
    }
    & $VenvPython -m pip install -r (Join-Path $ProjectRoot "requirements.txt")
}

# Pick port 8000 if free, otherwise automatically fall back to the next open port
$Port = 8000
for ($p = 8000; $p -le 8020; $p++) {
    $busy = Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue
    if (-not $busy) {
        $Port = $p
        break
    }
}

if ($Port -ne 8000) {
    Write-Host "Port 8000 is already in use — starting ClipTube on port $Port instead." -ForegroundColor Yellow
}
Write-Host "Starting ClipTube at http://127.0.0.1:$Port ..." -ForegroundColor Green
Set-Location $ProjectRoot
& $VenvPython -m uvicorn backend.main:app --host 127.0.0.1 --port $Port
