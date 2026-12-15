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
if ($token -notmatch '^[A-Za-z0-9_-]{32,128}$') { throw 'DPAPI_TOKEN_READ_TEST_FAILED' }
$token = $null

$receipt = Get-Content -LiteralPath (Join-Path $target 'install-receipt.json') -Raw | ConvertFrom-Json
if ($receipt.state -ne 'READY' -or $receipt.commit -cne $Commit -or $receipt.real_orders_allowed -ne $false) {
    throw 'INSTALL_RECEIPT_INVALID'
}
$py = Join-Path $target '.venv\Scripts\python.exe'
$deploy = Join-Path $target 'scripts\windows_deploy.py'
# Read-only verification of the fresh install (backend not running).
$verify = & $py -I -B $deploy verify
if ($LASTEXITCODE -ne 0 -or (($verify -join "`n") -notmatch 'VERIFY_PASS')) { throw 'VERIFY_FAILED' }
# Operator-approved sources and the AI Office link reach the backend; the token stays DPAPI-only.
$alphabet = [char[]]'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789'
$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
$bytes = New-Object byte[] 48
$rng.GetBytes($bytes)
$officeToken = -join ($bytes | ForEach-Object { $alphabet[$_ % $alphabet.Length] })
$ca = Join-Path $workspace 'office-ca-fixture.pem'
Set-Content -LiteralPath $ca -Value 'fixture certificate file' -Encoding ascii
$officeToken | & $py -I -B $deploy configure --approve-binance-observations --office-health-port 8443 --office-ca-file $ca --office-read-token-stdin
if ($LASTEXITCODE -ne 0) { throw 'CONFIGURE_FAILED' }
$config = Get-Content -LiteralPath (Join-Path $target 'operator-config.json') -Raw
if ($config.Contains($officeToken)) { throw 'OFFICE_TOKEN_STORED_IN_PLAINTEXT' }
$parsed = $config | ConvertFrom-Json
if (-not $parsed.binance_observations_approved -or $parsed.solana_observations_approved -or
    -not $parsed.office_read_token_configured -or $parsed.real_orders_allowed -ne $false) {
    throw 'OPERATOR_CONFIG_NOT_APPLIED'
}
$check = @'
import importlib.util, sys
spec = importlib.util.spec_from_file_location("d", sys.argv[1])
d = importlib.util.module_from_spec(spec); spec.loader.exec_module(d)
root, receipt, token = d.load_install()
operator, office = d.load_operator(root, receipt)
env = d.runtime_env(root, receipt, token, operator, office)
expected = sys.stdin.readline().strip()
assert env["ALODBE_OFFICE_READ_TOKEN"] == expected
assert env["ALODBE_OFFICE_HEALTH_PORT"] == "8443"
assert env["ALODBE_BINANCE_OBSERVATIONS_APPROVED"] == "true"
assert env["ALODBE_SOLANA_OBSERVATIONS_APPROVED"] == "false"
assert env["ALODBE_LIVE_TRADING"] == "false"
print("OPERATOR_RUNTIME_ENV_OK")
'@
$checkFile = Join-Path $workspace 'operator_env_check.py'
Set-Content -LiteralPath $checkFile -Value $check -Encoding ascii
$result = $officeToken | & $py -I -B $checkFile $deploy
if ($LASTEXITCODE -ne 0 -or (($result -join "`n") -notmatch 'OPERATOR_RUNTIME_ENV_OK')) { throw 'OPERATOR_RUNTIME_ENV_FAILED' }
$officeToken = $null
# Auto paper sources: licensed equity feed markets, universe and ETRE signal path reach the backend.
$signal = Join-Path $workspace 'etre-signal.json'
& $py -I -B $deploy configure --quote-feed-markets 'bist,xetra' --auto-paper-universe 'bist=THYAO;xetra=SAP' --etre-signal-file $signal
if ($LASTEXITCODE -ne 0) { throw 'AUTO_PAPER_CONFIGURE_FAILED' }
$autoCheck = @'
import importlib.util, sys
spec = importlib.util.spec_from_file_location("d", sys.argv[1])
d = importlib.util.module_from_spec(spec); spec.loader.exec_module(d)
root, receipt, token = d.load_install()
operator, office = d.load_operator(root, receipt)
env = d.runtime_env(root, receipt, token, operator, office)
assert env["ALODBE_QUOTE_FEED_MARKETS"] == "bist,xetra"
assert env["ALODBE_AUTO_PAPER_UNIVERSE"] == "bist=THYAO;xetra=SAP"
assert env["ALODBE_ETRE_SIGNAL_FILE"].endswith("etre-signal.json")
assert env["ALODBE_BEALOD_SIZE_QUOTES_APPROVED"] == "false"
assert env["ALODBE_LIVE_TRADING"] == "false"
print("AUTO_PAPER_RUNTIME_ENV_OK")
'@
$autoFile = Join-Path $workspace 'auto_env_check.py'
Set-Content -LiteralPath $autoFile -Value $autoCheck -Encoding ascii
$result = & $py -I -B $autoFile $deploy
if ($LASTEXITCODE -ne 0 -or (($result -join "`n") -notmatch 'AUTO_PAPER_RUNTIME_ENV_OK')) { throw 'AUTO_PAPER_RUNTIME_ENV_FAILED' }
# Back to all sources off for the rest of the test.
& $py -I -B $deploy configure
if ($LASTEXITCODE -ne 0) { throw 'CONFIGURE_RESET_FAILED' }
if (Test-Path -LiteralPath (Join-Path $target 'secrets\office_read.dpapi')) { throw 'OFFICE_TOKEN_NOT_REMOVED' }
# Verify all libraries together, not only in separate CI environments.
& $py -I -m pip install -e ((Join-Path $target 'backend') + '[dev]')
if ($LASTEXITCODE -ne 0) { throw 'INSTALL_TEST_DEPENDENCIES_FAILED' }
$env:ALODBE_REQUIRE_ML_TESTS = '1'
$env:ALODBE_REQUIRE_QLIB_TESTS = '1'
$env:ALODBE_REQUIRE_TORCH_TESTS = '1'
# Both simulation engines are mandatory in the combined full profile: a missing one fails.
$env:ALODBE_REQUIRE_SIMULATION = 'vectorbt,nautilus'
Push-Location (Join-Path $target 'backend')
try {
    & $py -I -m pytest -rs tests/test_supervised.py tests/test_external_simulation.py tests/test_auto_paper_e2e.py tests/test_training_isolation.py tests/test_migrations_legacy.py
    if ($LASTEXITCODE -ne 0) { throw 'COMBINED_RESEARCH_TEST_FAILED' }
    & $py -I -m pip check
    if ($LASTEXITCODE -ne 0) { throw 'COMBINED_DEPENDENCY_CHECK_FAILED' }
} finally {
    Pop-Location
}
# The test installer has already stopped its own smoke-test backend.
Write-Host 'WINDOWS_PACKAGE_FULL_PROFILE_PASS'
