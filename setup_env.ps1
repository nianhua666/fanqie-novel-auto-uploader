$ErrorActionPreference = 'Stop'

$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $projectRoot

Write-Host "[1/4] Checking virtual environment..."
if (-not (Test-Path ".\.venv\Scripts\python.exe")) {
    python -m venv .venv
}

$pythonExe = ".\.venv\Scripts\python.exe"

Write-Host "[2/4] Upgrading pip..."
& $pythonExe -m pip install -U pip

Write-Host "[3/4] Installing runtime dependencies..."
& $pythonExe -m pip install -r requirements.txt

Write-Host "[4/4] Installing optional Playwright Chromium runtime..."
try {
    & $pythonExe -m playwright install chromium
}
catch {
    Write-Warning "Chromium runtime install failed. Edge launch will be used first. Error: $($_.Exception.Message)"
}

Write-Host "Environment setup complete."
Write-Host "Run with: .\\.venv\\Scripts\\python app.py"
