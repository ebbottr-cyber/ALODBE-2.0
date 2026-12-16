# Stop the ALODBE backend of this install only: the process that listens on the install's
# port AND runs this install's .venv python. Any other process is never touched.
[CmdletBinding()]
param([string]$InstallRoot = 'C:\ALODBE-2.0')
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$receiptFile = Join-Path $InstallRoot 'install-receipt.json'
if (-not (Test-Path -LiteralPath $receiptFile -PathType Leaf)) { throw 'INSTALL_NOT_FOUND' }
$port = [int](Get-Content -LiteralPath $receiptFile -Raw | ConvertFrom-Json).port
$venv = [IO.Path]::GetFullPath((Join-Path $InstallRoot '.venv')) + [IO.Path]::DirectorySeparatorChar
$listeners = @(Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue)
if ($listeners.Count -eq 0) { Write-Output "ALODBE_NOT_RUNNING port=$port"; exit 0 }
foreach ($l in $listeners) {
    $proc = Get-Process -Id $l.OwningProcess -ErrorAction SilentlyContinue
    if ($null -eq $proc) { continue }
    $exe = $proc.Path
    if (-not $exe -or -not ([IO.Path]::GetFullPath($exe)).StartsWith($venv, [StringComparison]::OrdinalIgnoreCase)) {
        throw "PORT_${port}_OWNED_BY_OTHER_PROCESS: $($proc.ProcessName) pid=$($proc.Id)"
    }
    Stop-Process -Id $proc.Id
    $proc.WaitForExit(15000) | Out-Null
    Write-Output "ALODBE_STOPPED pid=$($proc.Id) port=$port"
}
