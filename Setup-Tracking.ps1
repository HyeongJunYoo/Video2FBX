param([switch]$Check)
$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    # Separate worker processes share GEM's pinned Python/CUDA packages.
    $trackingPython = '.deps/gem-python/Scripts/python.exe'
    if (-not (Test-Path -LiteralPath $trackingPython)) {
        throw 'Run Setup-Gem.ps1 first to prepare the shared AI environment.'
    }
    if (-not $Check) {
        if (-not (Test-Path -LiteralPath '.deps/DAM4SAM/.git')) {
            git clone https://github.com/jovanavidenovic/DAM4SAM.git .deps/DAM4SAM
            if ($LASTEXITCODE -ne 0) { throw 'DAM4SAM source download failed' }
        }
        git -C .deps/DAM4SAM checkout aad389b85c224bd408da8923e8fcb96410cf7e30
        if ($LASTEXITCODE -ne 0) { throw 'DAM4SAM revision setup failed' }
    }
    $trackingArgs = @('-X', 'utf8', 'scripts/setup_tracking.py')
    if ($Check) { $trackingArgs += '--check' }
    & $trackingPython @trackingArgs
    if ($LASTEXITCODE -ne 0) { throw 'Tracking model preparation failed' }
} finally { Pop-Location }
