# Manual foreground start. Ctrl+C stops the new backend only; no service is installed.
[CmdletBinding()]
param([switch]$ShowToken)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'INSTALL_NOT_FOUND' }
$entry = Join-Path $PSScriptRoot 'windows_deploy.py'
$action = if ($ShowToken) { 'show-token' } else { 'start' }
& $python -I -B $entry $action
if ($LASTEXITCODE -ne 0) { throw "ALODBE_START_FAILED_EXIT_$LASTEXITCODE" }
