# Run during a maintenance window with the existing backend stopped.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$Package,
    [Parameter(Mandatory=$true)][ValidatePattern('^[0-9a-fA-F]{64}$')][string]$PackageSha256,
    [Parameter(Mandatory=$true)][ValidatePattern('^[0-9a-f]{64}$')][string]$Commit,
    [Parameter(Mandatory=$true)][ValidatePattern('^[0-9a-f]{64}$')][string]$InstalledCommit,
    [string]$InstallRoot = 'C:\ALODBE-2.0'
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$zip = (Resolve-Path -LiteralPath $Package).Path
$actual = (Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash
if ($actual -ine $PackageSha256) { throw 'ALODBE_ZIP_CHECKSUM_MISMATCH' }
$target = Join-Path ([IO.Path]::GetTempPath()) ('alodbe-update-' + [Guid]::NewGuid().ToString('N'))
try {
    Expand-Archive -LiteralPath $zip -DestinationPath $target
    $manifest = Get-Content -Raw -LiteralPath (Join-Path $target 'release-manifest.json') | ConvertFrom-Json
    if ($manifest.commit -cne $Commit -or $manifest.real_orders_allowed -ne $false) {
        throw 'ALODBE_RELEASE_MANIFEST_MISMATCH'
    }
    & (Join-Path $target 'scripts\update_windows.ps1') -Commit $Commit -InstalledCommit $InstalledCommit -InstallRoot $InstallRoot
} finally {
    if (Test-Path -LiteralPath $target -PathType Container) {
        Remove-Item -LiteralPath $target -Recurse -Force
    }
}
