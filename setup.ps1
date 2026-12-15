$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
uv venv --python 3.12 .venv --allow-existing
if ($LASTEXITCODE -ne 0) { throw 'Python environment failed' }
uv pip install --python .venv/Scripts/python.exe -r requirements.txt
if ($LASTEXITCODE -ne 0) { throw 'Dependencies failed' }
uv venv --python 3.11 .deps/blender-python --allow-existing
if ($LASTEXITCODE -ne 0) { throw 'Blender environment failed' }
uv pip install --python .deps/blender-python/Scripts/python.exe bpy==4.5.3 numpy scipy
if ($LASTEXITCODE -ne 0) { throw 'Blender Python installation failed' }
& ./Setup-Gem.ps1
if ($LASTEXITCODE -ne 0) { throw 'GEM setup failed' }
& ./Setup-Tracking.ps1
if ($LASTEXITCODE -ne 0) { throw 'Person tracking setup failed' }
