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

if (-not (Test-Path ".\dist\FanqieUploader\FanqieUploader.exe")) {
    Write-Host "EXE artifact not found. Running build_exe.ps1 first..."
    powershell -ExecutionPolicy Bypass -File .\build_exe.ps1 -Version $Version
}

$distInstallerDir = Join-Path $projectRoot "dist\installer"
if (-not (Test-Path $distInstallerDir)) {
    New-Item -ItemType Directory -Path $distInstallerDir | Out-Null
}

$iconPath = Join-Path $projectRoot "assets\fanqie_uploader.ico"
if (-not (Test-Path $iconPath)) {
    & $pythonExe .\scripts\generate_default_icon.py | Out-Null
}

$isccCandidates = @(
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
    "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    "C:\Program Files\Inno Setup 6\ISCC.exe"
)

$isccPath = $null
foreach ($candidate in $isccCandidates) {
    if (Test-Path $candidate) {
        $isccPath = $candidate
        break
    }
}

if (-not $isccPath) {
    $cmd = Get-Command ISCC.exe -ErrorAction SilentlyContinue
    if ($cmd) {
        $isccPath = $cmd.Source
    }
}

if (-not $isccPath) {
    throw "Inno Setup compiler (ISCC.exe) not found. Install Inno Setup 6 first."
}

$issFilePath = Join-Path $projectRoot ".runtime\FanqieUploader.iss"
if (-not (Test-Path (Split-Path $issFilePath -Parent))) {
    New-Item -ItemType Directory -Path (Split-Path $issFilePath -Parent) | Out-Null
}

$escapedProjectRoot = $projectRoot.Replace("\", "\\")
$escapedIconPath = $iconPath.Replace("\", "\\")

$issContent = @"
#define MyAppName "FanqieUploader"
#define MyAppVersion "$Version"
#define MyAppPublisher "FanqieUploader Team"
#define MyAppURL "https://fanqienovel.com"
#define MyAppExeName "FanqieUploader.exe"

[Setup]
AppId={{A4BFD9A2-1485-4B2A-9D4A-1F61BFB3E47F}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
DefaultDirName={localappdata}\Programs\{#MyAppName}
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
OutputDir=$escapedProjectRoot\\dist\\installer
OutputBaseFilename=FanqieUploader-setup-$Version
Compression=lzma
SolidCompression=yes
WizardStyle=modern
SetupIconFile=$escapedIconPath

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional icons:"; Flags: unchecked

[Files]
Source: "$escapedProjectRoot\\dist\\FanqieUploader\\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\\{#MyAppName}"; Filename: "{app}\\{#MyAppExeName}"
Name: "{autodesktop}\\{#MyAppName}"; Filename: "{app}\\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\\{#MyAppExeName}"; Description: "Launch {#MyAppName}"; Flags: nowait postinstall skipifsilent
"@

Set-Content -Path $issFilePath -Encoding UTF8 -Value $issContent

Write-Host "Running Inno Setup compiler..."
& $isccPath /Q $issFilePath

if ($LASTEXITCODE -ne 0) {
    throw "Inno Setup compilation failed with exit code $LASTEXITCODE"
}

$installerPath = Join-Path $distInstallerDir "FanqieUploader-setup-$Version.exe"
if (-not (Test-Path $installerPath)) {
    throw "Installer artifact missing: $installerPath"
}

Write-Host "Installer build complete: .\\dist\\installer"
