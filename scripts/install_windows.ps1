# Run only from an extracted, commit-bound package. Windows PowerShell 5.1+.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)]
    [ValidatePattern('^[0-9a-f]{64}$')]
    [string]$Commit,
    [string]$InstallRoot = 'C:\ALODBE-2.0',
    [string]$Python = 'C:\Python312\python.exe',
    [ValidateRange(1024,65535)][int]$Port = 8710,
    [ValidateSet('core','full')][string]$Profile = 'full',
    [string]$LegacyV131,
    [string]$EtreStatusFile
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) { throw 'PYTHON_312_NOT_FOUND' }
$entry = Join-Path $PSScriptRoot 'windows_deploy.py'
$argv = @('-I','-B',$entry,'install','--root',$InstallRoot,'--commit',$Commit,
    '--port',[string]$Port,'--profile',$Profile)
if ($LegacyV131) { $argv += @('--legacy-v131',$LegacyV131) }
if ($EtreStatusFile) { $argv += @('--etre-status-file',$EtreStatusFile) }
& $Python @argv
if ($LASTEXITCODE -ne 0) { throw "ALODBE_INSTALL_FAILED_EXIT_$LASTEXITCODE" }
