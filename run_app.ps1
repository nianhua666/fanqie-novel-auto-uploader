$ErrorActionPreference = 'Stop'

$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $projectRoot

if (-not (Test-Path ".\.venv\Scripts\python.exe")) {
    Write-Host "Virtual environment not found. Running setup_env.ps1..."
    powershell -ExecutionPolicy Bypass -File .\setup_env.ps1
}

& .\.venv\Scripts\python.exe app.py
