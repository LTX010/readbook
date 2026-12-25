$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $Root
try {
    $Python = Join-Path $Root '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $Python)) {
        throw 'Run uv sync --frozen --python 3.12 first.'
    }
    if (-not (Test-Path -LiteralPath 'frontend\dist\index.html')) {
        throw 'Build first with npm.cmd ci --prefix frontend and npm.cmd run build --prefix frontend.'
    }
    $AppPort = if ($env:APP_PORT) { [int]$env:APP_PORT } else { 8765 }
    & $Python -m uvicorn backend.main:app --host 127.0.0.1 --port $AppPort --no-access-log
    if ($LASTEXITCODE -ne 0) { throw 'Application failed to start.' }
} finally {
    Pop-Location
}
