param(
    [switch]$OneFile,
    [string]$Version = ""
)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $projectRoot

function Stop-FanqieUploaderProcess {
    $targets = Get-CimInstance Win32_Process -Filter "Name = 'FanqieUploader.exe'" -ErrorAction SilentlyContinue
    foreach ($item in $targets) {
        $path = $item.ExecutablePath
        if (-not $path) { continue }
        if ($path.StartsWith($projectRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
            try {
                Stop-Process -Id $item.ProcessId -Force -ErrorAction Stop
            }
            catch {
            }
        }
    }
}

function Remove-TreeWithRetry {
    param(
        [string]$Path,
        [int]$Retry = 3
    )

    if (-not (Test-Path $Path)) {
        return
    }

    for ($i = 1; $i -le $Retry; $i++) {
        try {
            Remove-Item -Recurse -Force $Path -ErrorAction Stop
            return
        }
        catch {
            if ($i -eq $Retry) {
                throw
            }
            Start-Sleep -Seconds 1
        }
    }
}

if (-not (Test-Path ".\.venv\Scripts\python.exe")) {
    Write-Host "Virtual environment not found. Running setup_env.ps1..."
    powershell -ExecutionPolicy Bypass -File .\setup_env.ps1
}

$pythonExe = ".\.venv\Scripts\python.exe"

if (-not $Version) {
    $Version = & $pythonExe -c "import fanqie_uploader; print(fanqie_uploader.__version__)"
    $Version = $Version.Trim()
}

$iconPath = Join-Path $projectRoot "assets\fanqie_uploader.ico"
$versionFilePath = Join-Path $projectRoot ".runtime\version_info.txt"

if (-not (Test-Path (Split-Path $versionFilePath -Parent))) {
    New-Item -ItemType Directory -Path (Split-Path $versionFilePath -Parent) | Out-Null
}

Write-Host "[1/5] Installing packaging dependencies..."
& $pythonExe -m pip install -r requirements-dev.txt

Write-Host "[2/5] Generating default icon..."
& $pythonExe .\scripts\generate_default_icon.py | Out-Null

Write-Host "[3/5] Generating version metadata..."
& $pythonExe .\scripts\create_version_file.py --version $Version --output $versionFilePath | Out-Null

Write-Host "[4/5] Cleaning previous build artifacts..."
Stop-FanqieUploaderProcess
Remove-TreeWithRetry -Path ".\build"
Remove-TreeWithRetry -Path ".\dist"
if (Test-Path .\FanqieUploader.spec) { Remove-Item -Force .\FanqieUploader.spec }

$modeArg = "--onedir"
if ($OneFile) {
    $modeArg = "--onefile"
}

Write-Host "[5/5] Running PyInstaller build..."
& $pythonExe -m PyInstaller --noconfirm --clean `
    --name FanqieUploader `
    --windowed `
    --log-level WARN `
    --icon $iconPath `
    --version-file $versionFilePath `
    $modeArg `
    --collect-submodules playwright `
    --collect-data playwright `
    --hidden-import playwright.sync_api `
    app.py

if ($OneFile) {
    if (-not (Test-Path ".\dist\FanqieUploader.exe")) {
        throw "Onefile build failed: dist\\FanqieUploader.exe not found"
    }
    Write-Host "Build complete: .\\dist\\FanqieUploader.exe"
}
else {
    if (-not (Test-Path ".\dist\FanqieUploader\FanqieUploader.exe")) {
        throw "Onedir build failed: dist\\FanqieUploader\\FanqieUploader.exe not found"
    }
    Write-Host "Build complete: .\\dist\\FanqieUploader\\FanqieUploader.exe"
}

Write-Host "Cleaning intermediate build artifacts..."
Remove-TreeWithRetry -Path ".\build"
if (Test-Path .\FanqieUploader.spec) { Remove-Item -Force .\FanqieUploader.spec }
