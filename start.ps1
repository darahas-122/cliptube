$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"

if (-not (Test-Path $VenvPython)) {
    Write-Host "Creating virtual environment..." -ForegroundColor Cyan
    py -3.12 -m venv (Join-Path $ProjectRoot ".venv")
    & $VenvPython -m pip install -r (Join-Path $ProjectRoot "requirements.txt")
}

Write-Host "Starting ClipTube at http://127.0.0.1:8000 ..." -ForegroundColor Green
Set-Location $ProjectRoot
& $VenvPython -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
