param(
    [int]$LoopCount = 0,
    [int]$SleepSeconds = 30,
    [switch]$BuildExe,
    [switch]$BuildInstaller
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $projectRoot

if (-not (Test-Path ".\.venv\Scripts\python.exe")) {
    Write-Host "Virtual environment not found. Running setup_env.ps1..."
    powershell -ExecutionPolicy Bypass -File .\setup_env.ps1
}

$pythonExe = ".\.venv\Scripts\python.exe"
$iteration = 0

while ($true) {
    $iteration += 1
    Write-Host "[Loop $iteration] Compile + tests started..."

    & $pythonExe -m compileall app.py fanqie_uploader tests
    if ($LASTEXITCODE -ne 0) {
        throw "Compile check failed in loop $iteration"
    }

    & $pythonExe -m unittest discover -s tests -p "test_*.py"
    if ($LASTEXITCODE -ne 0) {
        throw "Unit tests failed in loop $iteration"
    }

    if ($BuildExe) {
        Write-Host "[Loop $iteration] Building EXE..."
        powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
        if ($LASTEXITCODE -ne 0) {
            throw "build_exe.ps1 failed in loop $iteration with exit code $LASTEXITCODE"
        }
    }

    if ($BuildInstaller) {
        Write-Host "[Loop $iteration] Building installer..."
        powershell -ExecutionPolicy Bypass -File .\build_installer.ps1
        if ($LASTEXITCODE -ne 0) {
            throw "build_installer.ps1 failed in loop $iteration with exit code $LASTEXITCODE"
        }
    }

    Write-Host "[Loop $iteration] Completed."

    if ($LoopCount -gt 0 -and $iteration -ge $LoopCount) {
        break
    }

    Start-Sleep -Seconds $SleepSeconds
}

Write-Host "Continuous polish loop completed."
