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
New-Item -ItemType Directory -Force -Path $buildDirectory | Out-Null
$buildInfoPath = Join-Path $buildDirectory "build_info.json"
$commit = (& git -C $projectRoot rev-parse HEAD 2>$null)
if ($LASTEXITCODE -ne 0 -or -not $commit) { $commit = "unknown" }
$dirty = [bool](& git -C $projectRoot status --porcelain --untracked-files=no 2>$null)
$buildInfo = @{
    version = "3.0"
    commit = $commit.Trim()
    dirty = $dirty
    built_at_utc = [DateTime]::UtcNow.ToString("o")
    signed = [bool]$env:AVENTA_SIGNING_CERT_SHA1
}
$buildInfoJson = $buildInfo | ConvertTo-Json -Depth 4
[System.IO.File]::WriteAllText(
    $buildInfoPath, $buildInfoJson,
    [System.Text.UTF8Encoding]::new($false)
)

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
        --add-data "$buildInfoPath;." `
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
        --add-data "$buildInfoPath;." `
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

$signingThumbprint = $env:AVENTA_SIGNING_CERT_SHA1
if ($signingThumbprint) {
    $signTool = Get-Command "signtool.exe" -ErrorAction SilentlyContinue
    if (-not $signTool) { throw "signtool.exe tidak ditemukan; pasang Windows SDK." }
    $timestampUrl = if ($env:AVENTA_TIMESTAMP_URL) {
        $env:AVENTA_TIMESTAMP_URL
    } else { "http://timestamp.digicert.com" }
    foreach ($path in @($exePath, $tunerExePath)) {
        & $signTool.Source sign /sha1 $signingThumbprint /fd SHA256 `
            /tr $timestampUrl /td SHA256 $path
        if ($LASTEXITCODE -ne 0) { throw "Code signing gagal untuk $path." }
        & $signTool.Source verify /pa $path
        if ($LASTEXITCODE -ne 0) { throw "Verifikasi tanda tangan gagal untuk $path." }
    }
} else {
    Write-Warning "Build tidak ditandatangani: AVENTA_SIGNING_CERT_SHA1 tidak diatur."
}

$packages = & python -m pip list --format=json | ConvertFrom-Json
if ($LASTEXITCODE -ne 0) { throw "Tidak dapat membaca daftar paket untuk SBOM." }
$components = @($packages | ForEach-Object {
    $packageName = $_.name.ToLowerInvariant() -replace "_", "-"
    @{
        type = "library"
        name = $_.name
        version = $_.version
        purl = "pkg:pypi/$packageName@$($_.version)"
    }
})
$sbomPath = Join-Path $distDirectory "$buildName.sbom.json"
$sbom = @{
    bomFormat = "CycloneDX"
    specVersion = "1.5"
    serialNumber = "urn:uuid:$([guid]::NewGuid())"
    version = 1
    metadata = @{
        timestamp = [DateTime]::UtcNow.ToString("o")
        properties = @(@{ name = "git.commit"; value = $buildInfo.commit })
    }
    components = $components
}
$sbomJson = $sbom | ConvertTo-Json -Depth 8
[System.IO.File]::WriteAllText(
    $sbomPath, $sbomJson, [System.Text.UTF8Encoding]::new($false)
)

foreach ($path in @($exePath, $tunerExePath, $sbomPath, $buildInfoPath)) {
    $hash = (Get-FileHash -Path $path -Algorithm SHA256).Hash.ToLowerInvariant()
    $checksumPath = "$path.sha256"
    [System.IO.File]::WriteAllText(
        $checksumPath, "$hash  $(Split-Path -Leaf $path)`n",
        [System.Text.UTF8Encoding]::new($false)
    )
}
$provenance = @{
    version = $buildInfo.version
    build_number = $buildNumber
    build_timestamp = $timestamp
    commit = $buildInfo.commit
    dirty = $buildInfo.dirty
    python_version = (& python --version 2>&1).ToString()
    signed = [bool]$signingThumbprint
    artifacts = @(
        (Split-Path -Leaf $exePath), (Split-Path -Leaf $tunerExePath),
        (Split-Path -Leaf $sbomPath)
    )
}
$provenancePath = Join-Path $distDirectory "$buildName.provenance.json"
[System.IO.File]::WriteAllText(
    $provenancePath, ($provenance | ConvertTo-Json -Depth 6),
    [System.Text.UTF8Encoding]::new($false)
)

Write-Host ""
Write-Host "Build berhasil:"
Write-Host "Nomor build : $buildNumber"
Write-Host "Timestamp   : $timestamp"
Write-Host "File        : $exePath"
Write-Host "Backtest    : $tunerExePath"
