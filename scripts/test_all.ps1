# Run every automated check. Each native command's exit code is checked immediately,
# so an intermediate failure (e.g. typecheck) can never be hidden by a later success.
$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')
function Invoke-Step([string]$Name, [scriptblock]$Command) {
    & $Command
    if ($LASTEXITCODE -ne 0) {
        Write-Host "FAILED: $Name (exit $LASTEXITCODE)"
        exit 1
    }
}
Invoke-Step 'ruff check' { & .\.venv\Scripts\ruff.exe check backend }
Invoke-Step 'ruff format' { & .\.venv\Scripts\ruff.exe format --check backend }
Push-Location backend
try { Invoke-Step 'pytest' { & ..\.venv\Scripts\python.exe -m pytest } } finally { Pop-Location }
Push-Location frontend
try {
    Invoke-Step 'typecheck' { npm run typecheck }
    Invoke-Step 'frontend tests' { npm test }
    Invoke-Step 'frontend build' { npm run build }
} finally { Pop-Location }
Write-Host 'ALL_CHECKS_PASS'
exit 0
