# CI only. Use temporary directories and an available loopback port.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$Package,
    [Parameter(Mandatory=$true)][string]$Commit,
    [Parameter(Mandatory=$true)][string]$Python
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$workspace = Join-Path $env:RUNNER_TEMP ('alodbe-release-test-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $workspace | Out-Null
$source = Join-Path $workspace 'package'
$target = Join-Path $workspace 'installed'
Expand-Archive -LiteralPath $Package -DestinationPath $source
$installer = Join-Path $source 'scripts\install_windows.ps1'
$listener = New-Object System.Net.Sockets.TcpListener ([Net.IPAddress]::Loopback),0
$listener.Start()
try {
    $port = $listener.LocalEndpoint.Port
    # A held port must block before creating the target directory.
    & $Python -I -B (Join-Path $source 'scripts\windows_deploy.py') install --root $target --commit $Commit --port $port --profile core
    if ($LASTEXITCODE -eq 0 -or (Test-Path -LiteralPath $target)) { throw 'PORT_CONFLICT_TEST_FAILED' }
} finally {
    $listener.Stop()
}
& $installer -Commit $Commit -InstallRoot $target -Python $Python -Port $port -Profile full
$receipt = Get-Content -LiteralPath (Join-Path $target 'install-receipt.json') -Raw | ConvertFrom-Json
if ($receipt.state -ne 'READY' -or $receipt.commit -cne $Commit -or $receipt.real_orders_allowed -ne $false) {
    throw 'INSTALL_RECEIPT_INVALID'
}
$py = Join-Path $target '.venv\Scripts\python.exe'
# Verify all libraries together, not only in separate CI environments.
& $py -I -m pip install -e ((Join-Path $target 'backend') + '[dev]')
if ($LASTEXITCODE -ne 0) { throw 'INSTALL_TEST_DEPENDENCIES_FAILED' }
$env:ALODBE_REQUIRE_ML_TESTS = '1'
$env:ALODBE_REQUIRE_QLIB_TESTS = '1'
$env:ALODBE_REQUIRE_TORCH_TESTS = '1'
Push-Location (Join-Path $target 'backend')
try {
    & $py -I -m pytest tests/test_supervised.py tests/test_external_simulation.py
    if ($LASTEXITCODE -ne 0) { throw 'COMBINED_RESEARCH_TEST_FAILED' }
    & $py -I -m pip check
    if ($LASTEXITCODE -ne 0) { throw 'COMBINED_DEPENDENCY_CHECK_FAILED' }
} finally {
    Pop-Location
}
# The test installer has already stopped its own smoke-test backend.
Write-Host 'WINDOWS_PACKAGE_FULL_PROFILE_PASS'
