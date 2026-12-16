# Return to the release saved in an update backup (backups\<name>). Stop the backend first.
# The current state is backed up before anything changes; nothing is deleted. The
# database is replaced by the saved one only with -RestoreDatabase (later paper activity
# then stays only in the pre-rollback safety backup).
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)]
    [ValidatePattern('^[0-9]{8}T[0-9]{6}Z-[0-9a-z-]{1,40}$')]
    [string]$Backup,
    [switch]$RestoreDatabase,
    [string]$InstallRoot = 'C:\ALODBE-2.0'
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$python = Join-Path $InstallRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'INSTALL_NOT_FOUND' }
$argv = @('-I', '-B', (Join-Path $InstallRoot 'scripts\windows_deploy.py'), 'rollback', '--root', $InstallRoot, '--backup', $Backup)
if ($RestoreDatabase) { $argv += '--restore-database' }
& $python @argv
if ($LASTEXITCODE -ne 0) { throw "ALODBE_ROLLBACK_FAILED_EXIT_$LASTEXITCODE" }
