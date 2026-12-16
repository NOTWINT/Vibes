param(
    [switch]$IncludeCuda,
    [switch]$BundleBaseModel,
    [switch]$IncludeOptionalVision
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$VenvPy = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPy)) {
    Write-Error "Virtual environment not found at $VenvPy. Create .venv and install requirements.txt first."
    exit 1
}

# 1. Read APP_VERSION dynamically from vibes/__init__.py
$InitContent = Get-Content (Join-Path $PSScriptRoot "vibes\__init__.py") -Raw
if ($InitContent -match 'APP_VERSION\s*=\s*"([^"]+)"') {
    $AppVersion = $Matches[1]
} else {
    Write-Error "Could not parse APP_VERSION from vibes/__init__.py"
    exit 1
}
Write-Host "Building Vibes v$AppVersion (IncludeCuda=$IncludeCuda, BundleBaseModel=$BundleBaseModel, OptionalVision=$IncludeOptionalVision)" -ForegroundColor Cyan

# 2. Ensure PyInstaller is installed in .venv
$PyInstallerExe = Join-Path $PSScriptRoot ".venv\Scripts\pyinstaller.exe"
if (-not (Test-Path $PyInstallerExe)) {
    Write-Host "Installing PyInstaller into .venv..." -ForegroundColor Yellow
    & $VenvPy -m pip install --upgrade pyinstaller
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $PyInstallerExe)) {
        Write-Error "Failed to install PyInstaller."
        exit 1
    }
}

# 3. Configure environment toggles for vibes.spec
$env:VIBES_BUNDLE_CUDA = if ($IncludeCuda) { "1" } else { "0" }
$env:VIBES_BUNDLE_OPTIONAL_VISION = if ($IncludeOptionalVision) { "1" } else { "0" }
$env:VIBES_BUNDLE_WHISPER_DIR = ""

if ($BundleBaseModel) {
    $Candidates = @()
    if ($env:HF_HOME) {
        $Candidates += (Join-Path $env:HF_HOME "hub")
        $Candidates += $env:HF_HOME
    }
    $Candidates += (Join-Path $env:USERPROFILE ".cache\huggingface\hub")

    $SnapshotDir = $null
    foreach ($Root in $Candidates) {
        $SnapRoot = Join-Path $Root "models--Systran--faster-whisper-base.en\snapshots"
        if (Test-Path $SnapRoot) {
            $Found = Get-ChildItem -Path $SnapRoot -Directory | Sort-Object LastWriteTime -Descending | Where-Object { Test-Path (Join-Path $_.FullName "model.bin") } | Select-Object -First 1
            if ($Found) {
                $SnapshotDir = $Found.FullName
                break
            }
        }
    }

    if (-not $SnapshotDir) {
        Write-Error "Could not locate local Hugging Face 'models--Systran--faster-whisper-base.en' snapshot. Run Vibes once or set HF_HOME before using -BundleBaseModel."
        exit 1
    }
    $env:VIBES_BUNDLE_WHISPER_DIR = $SnapshotDir
    Write-Host "Bundling Whisper base.en from: $SnapshotDir" -ForegroundColor Green
}

# 4. Run PyInstaller
$PyInstallerExe = Join-Path $PSScriptRoot ".venv\Scripts\pyinstaller.exe"
& $PyInstallerExe --clean --noconfirm (Join-Path $PSScriptRoot "vibes.spec")
if ($LASTEXITCODE -ne 0) {
    Write-Error "PyInstaller build failed with exit code $LASTEXITCODE"
    exit 1
}

# 5. Copy GPLv3 compliance files & Zip dist\Vibes
$DistDir = Join-Path $PSScriptRoot "dist\Vibes"
Copy-Item (Join-Path $PSScriptRoot "LICENSE") (Join-Path $DistDir "LICENSE") -Force
Copy-Item (Join-Path $PSScriptRoot "README.md") (Join-Path $DistDir "README.md") -Force
$Suffix = if ($IncludeCuda) { "-CUDA" } else { "" }
$ZipName = "Vibes-v$AppVersion-Windows$Suffix.zip"
$ZipPath = Join-Path $PSScriptRoot "dist\$ZipName"

if (Test-Path $ZipPath) {
    Remove-Item $ZipPath -Force
}
Write-Host "Compressing $DistDir -> $ZipPath ..." -ForegroundColor Cyan
Compress-Archive -Path $DistDir -DestinationPath $ZipPath -Force

# 6. Print build metrics & SHA-256
$FolderBytes = (Get-ChildItem -Path $DistDir -Recurse -File | Measure-Object -Property Length -Sum).Sum
$FolderMB = [math]::Round($FolderBytes / 1MB, 2)
$ZipMB = [math]::Round((Get-Item $ZipPath).Length / 1MB, 2)
$Hash = (Get-FileHash -Path $ZipPath -Algorithm SHA256).Hash

Write-Host ""
Write-Host "=== Build Complete ===" -ForegroundColor Green
Write-Host "Unzipped Folder : $DistDir ($FolderMB MB)"
Write-Host "Zip Archive     : $ZipPath ($ZipMB MB)"
Write-Host "SHA256          : $Hash"
