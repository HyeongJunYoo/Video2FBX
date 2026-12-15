$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    if (-not (Test-Path -LiteralPath '.deps/GEM-X/.git')) {
        git clone https://github.com/NVlabs/GEM-X.git .deps/GEM-X
        if ($LASTEXITCODE -ne 0) { throw 'GEM-X clone failed' }
    }
    git -C .deps/GEM-X checkout 32992550dba114c62243fb55e361311972dce8f9
    if ($LASTEXITCODE -ne 0) { throw 'GEM-X revision setup failed' }
    $previousLfs = $env:GIT_LFS_SKIP_SMUDGE
    $env:GIT_LFS_SKIP_SMUDGE = '1'
    try { git -C .deps/GEM-X submodule update --init third_party/soma third_party/sam-3d-body }
    finally { $env:GIT_LFS_SKIP_SMUDGE = $previousLfs }
    if ($LASTEXITCODE -ne 0) { throw 'GEM-X submodule setup failed' }
    uv venv --python 3.12 .deps/gem-python --allow-existing
    if ($LASTEXITCODE -ne 0) { throw 'GEM environment failed' }
    uv pip install --python .deps/gem-python/Scripts/python.exe torch==2.10.0 torchvision==0.25.0 --index-url https://download.pytorch.org/whl/cu126
    if ($LASTEXITCODE -ne 0) { throw 'GEM CUDA installation failed' }
    uv pip install --python .deps/gem-python/Scripts/python.exe -r requirements-gem.txt
    if ($LASTEXITCODE -ne 0) { throw 'GEM dependencies failed' }
    uv pip install --python .deps/gem-python/Scripts/python.exe --no-deps -e .deps/GEM-X -e .deps/GEM-X/third_party/soma
    if ($LASTEXITCODE -ne 0) { throw 'GEM package installation failed' }
    $gemAlias = Join-Path $env:LOCALAPPDATA 'mocap-gem-runtime'
    $gemTarget = (Resolve-Path -LiteralPath '.deps/gem-python').Path
    if (Test-Path -LiteralPath $gemAlias) {
        if ((Get-Item -LiteralPath $gemAlias).Target -ne $gemTarget) { throw 'GEM ASCII runtime alias belongs to another workspace.' }
    } else {
        New-Item -ItemType Junction -Path $gemAlias -Target $gemTarget | Out-Null
    }
    & .deps/gem-python/Scripts/python.exe -X utf8 -u scripts/setup_gem.py
    if ($LASTEXITCODE -ne 0) { throw 'GEM model preparation failed' }
} finally { Pop-Location }
