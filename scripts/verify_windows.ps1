# Read-only post-install verification. Writes nothing; starts and stops nothing.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'INSTALL_NOT_FOUND' }
& $python -I -B (Join-Path $PSScriptRoot 'windows_deploy.py') verify
if ($LASTEXITCODE -ne 0) { throw "ALODBE_VERIFY_FAILED_EXIT_$LASTEXITCODE" }
