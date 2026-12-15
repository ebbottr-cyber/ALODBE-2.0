# In-place update of an existing ALODBE install from this extracted, commit-bound package.
# Stop the backend first. Nothing is reinstalled from scratch: the code is replaced after
# a verified backup (code, receipt, operator config, database), the database is migrated,
# the paper ledger and the V131 history are checked unchanged, and any failure rolls back.
# DPAPI secrets and var\history are never copied, moved or rewritten.
# No market is activated: auto paper stays an explicit per-market operator action.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)]
    [ValidatePattern('^[0-9a-f]{64}$')]
    [string]$Commit,
    # The commit in the install receipt; the update refuses any other installed release.
    [Parameter(Mandatory=$true)]
    [ValidatePattern('^[0-9a-f]{64}$')]
    [string]$InstalledCommit,
    [string]$InstallRoot = 'C:\ALODBE-2.0'
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$python = Join-Path $InstallRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'INSTALL_NOT_FOUND' }
$entry = Join-Path $PSScriptRoot 'windows_deploy.py'
& $python -I -B $entry update --root $InstallRoot --commit $Commit --installed-commit $InstalledCommit
if ($LASTEXITCODE -ne 0) { throw "ALODBE_UPDATE_FAILED_EXIT_$LASTEXITCODE" }
