$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$distDirectory = Join-Path $projectRoot "dist"
$buildDirectory = Join-Path $projectRoot "build"
$iconPath = Join-Path $projectRoot "iconavpulse.ico"
$tunerScript = Join-Path $projectRoot "backtest_tuner.py"

if (-not (Test-Path (Join-Path $projectRoot "aventa_pulse_gui.py"))) {
    throw "File aventa_pulse_gui.py tidak ditemukan di folder proyek."
}
if (-not (Test-Path $iconPath)) {
    throw "File iconavpulse.ico tidak ditemukan di folder proyek."
}
if (-not (Test-Path $tunerScript)) {
    throw "File backtest_tuner.py tidak ditemukan di folder proyek."
}

New-Item -ItemType Directory -Force -Path $distDirectory | Out-Null
$highestBuild = Get-ChildItem -Path $distDirectory -Filter "AventaPulse_Build*_*.exe" -File |
    ForEach-Object {
        if ($_.BaseName -match "^AventaPulse_Build(\d+)_\d{8}_\d{6}$") {
            [int]$Matches[1]
        }
    } |
    Measure-Object -Maximum |
    Select-Object -ExpandProperty Maximum

$buildNumber = [int]$highestBuild + 1
$timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
$buildName = "AventaPulse_Build{0:D4}_{1}" -f $buildNumber, $timestamp
$exePath = Join-Path $distDirectory "$buildName.exe"

Push-Location $projectRoot
try {
    & python -m PyInstaller `
        --noconfirm `
        --clean `
        --onefile `
        --windowed `
        --name $buildName `
        --specpath $buildDirectory `
        --icon $iconPath `
        --collect-all customtkinter `
        --collect-all MetaTrader5 `
        aventa_pulse_gui.py

    if ($LASTEXITCODE -ne 0) {
        throw "PyInstaller gagal dengan exit code $LASTEXITCODE."
    }

    & python -m PyInstaller `
        --noconfirm `
        --clean `
        --onefile `
        --console `
        --name BacktestTuner `
        --specpath $buildDirectory `
        --collect-all MetaTrader5 `
        --hidden-import MetaTrader5 `
        --hidden-import numpy `
        backtest_tuner.py

    if ($LASTEXITCODE -ne 0) {
        throw "Build Backtest Tuner gagal dengan exit code $LASTEXITCODE."
    }
}
finally {
    Pop-Location
}

if (-not (Test-Path $exePath)) {
    throw "Build selesai tanpa menghasilkan file EXE yang diharapkan: $exePath"
}
$tunerExePath = Join-Path $distDirectory "BacktestTuner.exe"
if (-not (Test-Path $tunerExePath)) {
    throw "Build selesai tanpa menghasilkan file EXE Backtest Tuner: $tunerExePath"
}

Write-Host ""
Write-Host "Build berhasil:"
Write-Host "Nomor build : $buildNumber"
Write-Host "Timestamp   : $timestamp"
Write-Host "File        : $exePath"
Write-Host "Backtest    : $tunerExePath"
