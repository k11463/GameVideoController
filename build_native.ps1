$ErrorActionPreference = "Stop"
Push-Location $PSScriptRoot
try {
    $python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
    if (!(Test-Path $python)) { throw "Missing project .venv" }
    & $python -m PyInstaller --onefile --windowed --clean --noconfirm --name hotkey_worker --distpath Build --workpath Python/build --specpath Python Python/hotkey_worker.py
    if ($LASTEXITCODE -ne 0) { throw "Worker build failed" }
    $hash = (Get-FileHash -Algorithm SHA256 -LiteralPath Build/hotkey_worker.exe).Hash.ToLowerInvariant()
    Set-Content -LiteralPath Python/worker_build_hash.py -Encoding ascii -Value ('WORKER_SHA256 = "' + $hash + '"')
    & $python -m PyInstaller --onefile --console --clean --noconfirm --name native_host --distpath Build --workpath Python/build --specpath Python Python/native_host.py
    if ($LASTEXITCODE -ne 0) { throw "Native Host build failed" }
    Write-Host "Build complete. Worker SHA256: $hash" -ForegroundColor Green
} finally { Pop-Location }
