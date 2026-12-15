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
$listener = [System.Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback,0)
$listener.ExclusiveAddressUse = $true
$listener.Start()
try {
    $port = $listener.LocalEndpoint.Port
    # A held port must block before creating the target directory.
    & $Python -I -B (Join-Path $source 'scripts\windows_deploy.py') install --root $target --commit $Commit --port $port --profile core
    if ($LASTEXITCODE -eq 0 -or (Test-Path -LiteralPath $target)) { throw 'PORT_CONFLICT_TEST_FAILED' }
} finally {
    $listener.Stop()
}
# Detect package corruption before creating the install root.
$readme = Join-Path $source 'README.md'
$original = [IO.File]::ReadAllBytes($readme)
try {
    [IO.File]::AppendAllText($readme, 'tamper fixture')
    & $Python -I -B (Join-Path $source 'scripts\windows_deploy.py') install --root $target --commit $Commit --port $port --profile core
    if ($LASTEXITCODE -eq 0 -or (Test-Path -LiteralPath $target)) { throw 'PACKAGE_HASH_TEST_FAILED' }
} finally {
    [IO.File]::WriteAllBytes($readme,$original)
}

# Artificial legacy database, not a copy of any user's real database.
$legacy = Join-Path $workspace 'legacy-fixture.sqlite3'
$code = @'
import sqlite3, sys
with sqlite3.connect(sys.argv[1]) as c:
    c.execute("CREATE TABLE bars(market TEXT,venue TEXT,instrument_id TEXT,interval TEXT,opened_utc INTEGER,open TEXT,high TEXT,low TEXT,close TEXT,volume TEXT,source TEXT,fetched_utc INTEGER)")
    c.execute("INSERT INTO bars VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", ("BIST","XBIST","FIXTURE","1d",1704067200,"100","101","99","100","1000","fixture",1704153600))
'@
$code | & $Python -I -B - $legacy
if ($LASTEXITCODE -ne 0) { throw 'LEGACY_FIXTURE_FAILED' }
$before = (Get-FileHash -LiteralPath $legacy -Algorithm SHA256).Hash
$outside = Join-Path $workspace 'must-not-create'
# Prove inherited legacy environment cannot redirect the new backend.
$env:ALODBE_DATA_DIR = $outside
$env:ALODBE_LIVE_TRADING = 'true'
try {
    & $installer -Commit $Commit -InstallRoot $target -Python $Python -Port $port -Profile full -LegacyV131 $legacy
} finally {
    Remove-Item Env:ALODBE_DATA_DIR -ErrorAction SilentlyContinue
    Remove-Item Env:ALODBE_LIVE_TRADING -ErrorAction SilentlyContinue
}
if (Test-Path -LiteralPath $outside) { throw 'INHERITED_CONFIG_ESCAPED' }
if ((Get-FileHash -LiteralPath $legacy -Algorithm SHA256).Hash -cne $before) {
    throw 'LEGACY_SOURCE_MODIFIED'
}
if (-not (Test-Path -LiteralPath (Join-Path $target 'var\history\v131.sqlite3'))) {
    throw 'LEGACY_SNAPSHOT_NOT_CREATED'
}
# Refuse to reinstall over even a new, successful deployment.
& $Python -I -B (Join-Path $source 'scripts\windows_deploy.py') install --root $target --commit $Commit --port $port --profile core
if ($LASTEXITCODE -eq 0) { throw 'OVERWRITE_TEST_FAILED' }
$token = & (Join-Path $target 'scripts\start_windows.ps1') -ShowToken
if ($token -notmatch '^[A-Za-z0-9_-]{32,128}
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
) { throw 'DPAPI_TOKEN_READ_TEST_FAILED' }
$token = $null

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
