param([switch]$PrepareOnly, [switch]$VerifyAssets)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$OutputEncoding = [Console]::OutputEncoding
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$bundleRoot = Split-Path -Parent $PSScriptRoot
# ponytail: display name is Video2FBX, but the data folder keeps the old GEMXMocap name so existing installs (7.4GB models) are reused.
$appHome = if ($env:MOCAP_HOME) { [IO.Path]::GetFullPath($env:MOCAP_HOME) } else { Join-Path $env:LOCALAPPDATA 'GEMXMocap' }
$manifest = Get-Content -LiteralPath (Join-Path $bundleRoot 'bundle.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$setupMutex = $null
$ownsMutex = $false
$transcriptStarted = $false

function Get-Sha256([string]$Path) {
    return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}

function Get-VerifiedDownload($Asset, [string]$Destination) {
    if ((Test-Path -LiteralPath $Destination) -and (Get-Sha256 $Destination) -eq $Asset.sha256) { return }
    $partial = $Destination + '.part'
    $client = New-Object System.Net.WebClient
    try {
        # This first bootstrap archive is small. The Python installer handles
        # resumable, verified downloads for the much larger model files.
        for ($attempt = 1; $attempt -le 3; $attempt++) {
            try {
                Write-Host "Downloading the setup tool ($attempt/3)..."
                $client.DownloadFile([string]$Asset.url, $partial)
                if ((Get-Sha256 $partial) -ne $Asset.sha256) { throw 'The downloaded file failed verification.' }
                # Only publish an archive that matches the pinned release hash.
                [IO.File]::Copy($partial, $Destination, $true)
                return
            } catch {
                if ($attempt -eq 3) { throw }
                Start-Sleep -Seconds 2
            }
        }
    } finally { $client.Dispose() }
}

try {
    if (-not [Environment]::Is64BitOperatingSystem -or -not [Environment]::Is64BitProcess) {
        throw 'Run this on 64-bit Windows.'
    }
    if ($manifest.schema -ne 1 -or $manifest.uv.sha256 -notmatch '^[a-f0-9]{64}$') {
        throw 'The release settings file is invalid.'
    }
    New-Item -ItemType Directory -Path $appHome -Force | Out-Null
    $hashProvider = [Security.Cryptography.SHA256]::Create()
    try {
        $mutexHash = [BitConverter]::ToString($hashProvider.ComputeHash(
            [Text.Encoding]::UTF8.GetBytes($appHome.ToLowerInvariant()))).Replace('-', '')
    } finally { $hashProvider.Dispose() }
    $setupMutex = New-Object Threading.Mutex($false, ('Local\GEMXMocapSetup-' + $mutexHash))
    try { $ownsMutex = $setupMutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $ownsMutex = $true }
    if (-not $ownsMutex) {
        Write-Host 'Another window is preparing the app. Waiting for it to finish...'
        while (-not $ownsMutex) {
            try { $ownsMutex = $setupMutex.WaitOne(1000) } catch [Threading.AbandonedMutexException] { $ownsMutex = $true }
        }
    }
    $logDirectory = Join-Path $appHome 'logs'
    New-Item -ItemType Directory -Path $logDirectory -Force | Out-Null
    $setupLog = Join-Path $logDirectory ('setup-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.log')
    Start-Transcript -LiteralPath $setupLog -Force | Out-Null
    $transcriptStarted = $true
    Write-Host 'Preparing Video2FBX.'
    Write-Host ('App data folder: ' + $appHome)
    $uvDirectory = Join-Path $appHome ('tools\uv-' + $manifest.uv.version)
    New-Item -ItemType Directory -Path $uvDirectory -Force | Out-Null
    $uvExecutable = Join-Path $uvDirectory 'uv.exe'
    $uvArchive = Join-Path $uvDirectory 'uv.zip'
    $uvReceipt = Join-Path $uvDirectory 'verified.sha256'
    $uvReady = (Test-Path -LiteralPath $uvExecutable) -and (Test-Path -LiteralPath $uvReceipt)
    if ($uvReady) { $uvReady = (Get-Content -LiteralPath $uvReceipt -Raw).Trim() -eq $manifest.uv.sha256 }
    if (-not $uvReady) {
        Get-VerifiedDownload $manifest.uv $uvArchive
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        # The official pinned archive has only the two uv executables.
        $zip = [IO.Compression.ZipFile]::OpenRead($uvArchive)
        try {
            $entry = $zip.GetEntry('uv.exe')
            if ($null -eq $entry) { throw 'The setup tool archive has an unexpected layout.' }
            [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $uvExecutable, $true)
        } finally { $zip.Dispose() }
        [IO.File]::WriteAllText($uvReceipt, [string]$manifest.uv.sha256)
    }
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $appHome 'python'
    $env:UV_CACHE_DIR = Join-Path $appHome 'uv-cache'
    $env:UV_PYTHON_PREFERENCE = 'only-managed'
    $env:UV_NO_PROGRESS = '1'
    $env:UV_NO_CONFIG = '1'
    $env:PYTHONNOUSERSITE = '1'
    $env:PYTHONUTF8 = '1'
    $env:PYTHONIOENCODING = 'utf-8'
    $env:OPENBLAS_NUM_THREADS = '1'
    $env:PYTHONHOME = $null
    $env:PYTHONPATH = $null
    $pythonVersion = [string]$manifest.bootstrap_python
    # Reuse a managed Python on later launches without contacting the network.
    $pythonMatches = @(Get-ChildItem -LiteralPath $env:UV_PYTHON_INSTALL_DIR -Directory -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -like ("cpython-" + $pythonVersion + "-windows-x86_64-*") })
    if ($pythonMatches.Count -gt 0 -and (Test-Path -LiteralPath (Join-Path $pythonMatches[0].FullName 'python.exe'))) {
        $bootstrapPython = Join-Path $pythonMatches[0].FullName 'python.exe'
    } else {
        & $uvExecutable python install $pythonVersion --no-progress --no-bin --no-registry
        if ($LASTEXITCODE -ne 0) { throw 'Could not download Python for the app. Check your internet connection.' }
        $bootstrapPython = Join-Path $env:UV_PYTHON_INSTALL_DIR ('cpython-' + $pythonVersion + '-windows-x86_64-none\python.exe')
        if (-not (Test-Path -LiteralPath $bootstrapPython)) { throw 'Could not find Python for the app.' }
    }
    $prepareScript = Join-Path $PSScriptRoot 'prepare.py'
    $prepareArguments = @('-X', 'utf8', '-u', $prepareScript, '--bundle', $bundleRoot, '--home', $appHome, '--uv', $uvExecutable)
    if ($PrepareOnly) { $prepareArguments += '--prepare-only' }
    if ($VerifyAssets) { $prepareArguments += '--verify-assets' }
    & $bootstrapPython @prepareArguments
    if ($LASTEXITCODE -ne 0) { throw ('App setup stopped. Run this again to resume. Log: ' + $setupLog) }
} catch {
    Write-Host ''
    Write-Host $_.Exception.Message -ForegroundColor Red
    exit 1
} finally {
    if ($transcriptStarted) { Stop-Transcript | Out-Null }
    if ($ownsMutex) { $setupMutex.ReleaseMutex() }
    if ($null -ne $setupMutex) { $setupMutex.Dispose() }
}
