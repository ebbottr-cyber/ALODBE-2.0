# Verified backup of code, receipt, operator config and database (SQLite backup API).
# Stop the backend first. Secrets (DPAPI) and var\history are not copied or changed.
[CmdletBinding()]
param([string]$InstallRoot = 'C:\ALODBE-2.0')
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$python = Join-Path $InstallRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'INSTALL_NOT_FOUND' }
& $python -I -B (Join-Path $InstallRoot 'scripts\windows_deploy.py') backup --root $InstallRoot
if ($LASTEXITCODE -ne 0) { throw "ALODBE_BACKUP_FAILED_EXIT_$LASTEXITCODE" }
