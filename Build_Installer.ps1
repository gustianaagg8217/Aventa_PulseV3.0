$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$buildScript = Join-Path $projectRoot "Build_EXE.ps1"
$installerScript = Join-Path $projectRoot "Build_Installer.iss"
$distDirectory = Join-Path $projectRoot "dist"

$compilerCommand = Get-Command "ISCC.exe" -ErrorAction SilentlyContinue
$compilerPath = if ($compilerCommand) { $compilerCommand.Source }
if (-not $compilerPath) {
    $knownLocations = @(
        "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
        "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
    )
    $compilerPath = $knownLocations | Where-Object { Test-Path $_ } | Select-Object -First 1
}
if (-not $compilerPath) {
    throw "Inno Setup 6 tidak ditemukan. Pasang Inno Setup 6 di komputer build, lalu jalankan ulang file BAT ini."
}

Push-Location $projectRoot
try {
    & (Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe") `
        -NoProfile -ExecutionPolicy Bypass -File $buildScript
    if ($LASTEXITCODE -ne 0) {
        throw "Build aplikasi gagal dengan exit code $LASTEXITCODE."
    }

    $appExe = Get-ChildItem -Path $distDirectory -Filter "AventaPulse_Build*_*.exe" -File |
        Sort-Object LastWriteTime -Descending |
        Select-Object -First 1
    if (-not $appExe) {
        throw "EXE aplikasi hasil build tidak ditemukan di folder dist."
    }
    $tunerExe = Join-Path $distDirectory "BacktestTuner.exe"
    if (-not (Test-Path $tunerExe)) {
        throw "EXE Backtest Tuner hasil build tidak ditemukan: $tunerExe"
    }
    if ($appExe.BaseName -notmatch "^AventaPulse_Build(\d+)_(\d{8}_\d{6})$") {
        throw "Nama EXE hasil build tidak mengikuti format nomor dan timestamp."
    }

    $buildNumber = $Matches[1]
    $buildTimestamp = $Matches[2]
    & $compilerPath $installerScript `
        "/DBuildExePath=$($appExe.FullName)" `
        "/DBuildTunerExePath=$tunerExe" `
        "/DBuildNumber=$buildNumber" `
        "/DBuildTimestamp=$buildTimestamp"
    if ($LASTEXITCODE -ne 0) {
        throw "Pembuatan installer gagal dengan exit code $LASTEXITCODE."
    }

    $setupPath = Join-Path $distDirectory "AventaPulse_Setup_Build${buildNumber}_${buildTimestamp}.exe"
    if (-not (Test-Path $setupPath)) {
        throw "Compiler selesai tanpa menghasilkan installer yang diharapkan: $setupPath"
    }
    $signingThumbprint = $env:AVENTA_SIGNING_CERT_SHA1
    if ($signingThumbprint) {
        $signTool = Get-Command "signtool.exe" -ErrorAction SilentlyContinue
        if (-not $signTool) { throw "signtool.exe tidak ditemukan; pasang Windows SDK." }
        $timestampUrl = if ($env:AVENTA_TIMESTAMP_URL) {
            $env:AVENTA_TIMESTAMP_URL
        } else { "http://timestamp.digicert.com" }
        & $signTool.Source sign /sha1 $signingThumbprint /fd SHA256 `
            /tr $timestampUrl /td SHA256 $setupPath
        if ($LASTEXITCODE -ne 0) { throw "Code signing installer gagal." }
        & $signTool.Source verify /pa $setupPath
        if ($LASTEXITCODE -ne 0) { throw "Verifikasi tanda tangan installer gagal." }
    } else {
        Write-Warning "Installer tidak ditandatangani: AVENTA_SIGNING_CERT_SHA1 tidak diatur."
    }
    $installerHash = (Get-FileHash -Path $setupPath -Algorithm SHA256).Hash.ToLowerInvariant()
    [System.IO.File]::WriteAllText(
        "$setupPath.sha256", "$installerHash  $(Split-Path -Leaf $setupPath)`n",
        [System.Text.UTF8Encoding]::new($false)
    )

    Write-Host ""
    Write-Host "Installer berhasil dibuat:"
    Write-Host $setupPath
}
finally {
    Pop-Location
}
