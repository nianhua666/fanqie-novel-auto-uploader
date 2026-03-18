param(
    [string]$Version = ""
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $projectRoot

if (-not (Test-Path ".\.venv\Scripts\python.exe")) {
    Write-Host "Virtual environment not found. Running setup_env.ps1..."
    powershell -ExecutionPolicy Bypass -File .\setup_env.ps1
}

$pythonExe = ".\.venv\Scripts\python.exe"

if (-not $Version) {
    $Version = & $pythonExe -c "import fanqie_uploader; print(fanqie_uploader.__version__)"
    $Version = $Version.Trim()
}

Write-Host "[1/5] Compile + unit tests"
& $pythonExe -m compileall app.py fanqie_uploader tests
& $pythonExe -m unittest discover -s tests -p "test_*.py"

Write-Host "[2/5] Build EXE"
powershell -ExecutionPolicy Bypass -File .\build_exe.ps1 -Version $Version
if ($LASTEXITCODE -ne 0) {
    throw "build_exe.ps1 failed with exit code $LASTEXITCODE"
}

Write-Host "[3/5] Build installer"
powershell -ExecutionPolicy Bypass -File .\build_installer.ps1 -Version $Version
if ($LASTEXITCODE -ne 0) {
    throw "build_installer.ps1 failed with exit code $LASTEXITCODE"
}

$installerPath = Join-Path $projectRoot "dist\installer\FanqieUploader-setup-$Version.exe"
if (-not (Test-Path $installerPath)) {
    throw "Installer not found after build: $installerPath"
}

$smokeRoot = Join-Path $projectRoot ".runtime\smoke-install"
$installDir = Join-Path $smokeRoot "FanqieUploader-$Version"
if (Test-Path $installDir) {
    Remove-Item -Recurse -Force $installDir
}
if (-not (Test-Path $smokeRoot)) {
    New-Item -ItemType Directory -Path $smokeRoot | Out-Null
}

Write-Host "[4/5] Silent install smoke test"
& $installerPath /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /SP- /DIR="$installDir"
if ($LASTEXITCODE -ne 0) {
    throw "Installer silent run failed with exit code $LASTEXITCODE"
}

$installedExe = Join-Path $installDir "FanqieUploader.exe"
$deadline = (Get-Date).AddSeconds(20)
while (-not (Test-Path $installedExe) -and (Get-Date) -lt $deadline) {
    Start-Sleep -Seconds 1
}

if (-not (Test-Path $installedExe)) {
    throw "Installed executable missing: $installedExe"
}

Write-Host "[5/5] Installed EXE startup smoke test"
$running = Get-CimInstance Win32_Process -Filter "Name = 'FanqieUploader.exe'" -ErrorAction SilentlyContinue
foreach ($item in $running) {
    if ($item.ExecutablePath -and $item.ExecutablePath.StartsWith($projectRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
        try { Stop-Process -Id $item.ProcessId -Force -ErrorAction Stop } catch {}
    }
}

$proc = Start-Process -FilePath $installedExe -PassThru
Start-Sleep -Seconds 6
if ($proc.HasExited) {
    throw "Installed EXE exited early with code $($proc.ExitCode)"
}
Stop-Process -Id $proc.Id -Force

Write-Host "Release verification passed."
Write-Host "EXE: .\\dist\\FanqieUploader\\FanqieUploader.exe"
Write-Host "Installer: .\\dist\\installer\\FanqieUploader-setup-$Version.exe"
