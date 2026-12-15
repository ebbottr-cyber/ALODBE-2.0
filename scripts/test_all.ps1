$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")
& .\.venv\Scripts\ruff.exe check backend; if ($LASTEXITCODE) { exit 1 }
& .\.venv\Scripts\ruff.exe format --check backend; if ($LASTEXITCODE) { exit 1 }
Push-Location backend; & ..\.venv\Scripts\python.exe -m pytest; $r = $LASTEXITCODE; Pop-Location
if ($r) { exit 1 }
Push-Location frontend; npm run typecheck; npm test; npm run build; $r = $LASTEXITCODE; Pop-Location
exit $r
