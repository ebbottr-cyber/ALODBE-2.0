# CI only. Install the previous release (the VPS commit), add fixture data through that
# release's own ledger, then update it in place: first a forced migration failure that
# must roll back, then a successful update, then the combined full-profile tests.
# Every database here is an artificial fixture, never a copy of a user's data.
#
# Exit codes: every native call is checked right after it runs. The two expected
# failures (forced rollback, repeated update) are captured, checked for their exact
# reason and then cleared, so the script ends with exit 0 only when every check passed
# and with a non-zero exit (a thrown error) otherwise.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$OldPackage,
    [Parameter(Mandatory=$true)][ValidatePattern('^[0-9a-f]{64}$')][string]$OldCommit,
    [Parameter(Mandatory=$true)][string]$Package,
    [Parameter(Mandatory=$true)][ValidatePattern('^[0-9a-f]{64}$')][string]$Commit,
    [Parameter(Mandatory=$true)][string]$Python,
    [ValidateSet('core','full')][string]$Profile = 'full'
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Invoke-ExpectedFailure([string]$Label, [string]$Reason, [string[]]$Arguments) {
    # Runs a native command that must fail with $Reason; any other outcome throws.
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'  # its stderr is expected output, not an error
    try {
        $output = & $script:py @Arguments 2>&1 | ForEach-Object { "$_" }
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $previous
    }
    $output | Out-Host
    if ($code -eq 0) { throw "${Label}_DID_NOT_FAIL" }
    if (($output -join "`n") -notmatch [regex]::Escape($Reason)) { throw "${Label}_WRONG_REASON" }
    $global:LASTEXITCODE = 0  # the expected failure is consumed here, never leaked
    return ($output -join "`n")
}

function Assert-Native([string]$Label) {
    if ($LASTEXITCODE -ne 0) { throw "${Label}_EXIT_$LASTEXITCODE" }
}

$workspace = Join-Path $env:RUNNER_TEMP ('alodbe-update-test-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $workspace | Out-Null
$old = Join-Path $workspace 'old-package'
$new = Join-Path $workspace 'new-package'
$target = Join-Path $workspace 'installed'
Expand-Archive -LiteralPath $OldPackage -DestinationPath $old
Expand-Archive -LiteralPath $Package -DestinationPath $new
$listener = [System.Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback,0)
$listener.Start()
$port = $listener.LocalEndpoint.Port
$listener.Stop()

# Artificial V131 source (not a user's archive).
$legacy = Join-Path $workspace 'legacy-fixture.sqlite3'
$code = @'
import sqlite3, sys
with sqlite3.connect(sys.argv[1]) as c:
    c.execute("CREATE TABLE bars(market TEXT,venue TEXT,instrument_id TEXT,interval TEXT,opened_utc INTEGER,open TEXT,high TEXT,low TEXT,close TEXT,volume TEXT,source TEXT,fetched_utc INTEGER)")
    for i in range(300):
        c.execute("INSERT INTO bars VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", ("BIST","XBIST","FIXTURE","1d",1704067200+86400*i,"100","101","99","100","1000","fixture",1704153600))
'@
$code | & $Python -I -B - $legacy
Assert-Native 'LEGACY_FIXTURE'
& (Join-Path $old 'scripts\install_windows.ps1') -Commit $OldCommit -InstallRoot $target -Python $Python -Port $port -Profile $Profile -LegacyV131 $legacy -ApproveBinanceObservations
$script:py = Join-Path $target '.venv\Scripts\python.exe'
$py = $script:py
$receipt = Get-Content -LiteralPath (Join-Path $target 'install-receipt.json') -Raw | ConvertFrom-Json
if ($receipt.commit -cne $OldCommit -or $receipt.profile -ne $Profile) { throw 'OLD_INSTALL_RECEIPT_INVALID' }
Write-Host "OLD_RELEASE_INSTALLED: $OldCommit ($Profile)"

# Fixture ledger written through the OLD release's own PaperLedger: account, buy, sell.
$seed = @'
import sys
from datetime import UTC, datetime
from decimal import Decimal as D
from pathlib import Path
from alodbe.core.clock import FixedClock
from alodbe.core.db import Database
from alodbe.data.quotes import ExecutionQuote
from alodbe.data.registry import DataSourceRegistry
from alodbe.markets.base import OrderRequest
from alodbe.markets.registry import MarketRegistry
from alodbe.paper.ledger import PaperLedger
from alodbe.risk.manager import RiskManager
db = Database(Path(sys.argv[1]))
clock = FixedClock(datetime(2026, 12, 15, 15, 0, tzinfo=UTC))
ledger = PaperLedger(db, RiskManager(db, clock), clock)
engine = MarketRegistry(DataSourceRegistry()).get("nasdaq")
account = ledger.create_account(engine, "UPDATE FIXTURE", D("10000"), D("10"))
for side, qty in (("buy", D("5")), ("sell", D("2"))):
    quote = ExecutionQuote("nasdaq", "AAPL", side, D("100"), D("50"), clock.now(), "fixture")
    ledger.place_order(account["id"], engine, OrderRequest("AAPL", side, qty, quote.price, "fixture"), quote=quote)
print("LEDGER_FIXTURE", len(ledger.orders(account["id"])), len(ledger.positions(account["id"])))
'@
$seedFile = Join-Path $workspace 'seed_ledger.py'
Set-Content -LiteralPath $seedFile -Value $seed -Encoding ascii
& $py -I -B $seedFile (Join-Path $target 'var\alodbe.db')
Assert-Native 'LEDGER_FIXTURE'

$fingerprint = @'
import importlib.util, json, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("d", sys.argv[1])
d = importlib.util.module_from_spec(spec); spec.loader.exec_module(d)
print(json.dumps(d.database_fingerprint(Path(sys.argv[2])), sort_keys=True))
'@
$fpFile = Join-Path $workspace 'fingerprint.py'
Set-Content -LiteralPath $fpFile -Value $fingerprint -Encoding ascii
$newDeploy = Join-Path $new 'scripts\windows_deploy.py'
$database = Join-Path $target 'var\alodbe.db'
function Get-Fingerprint {
    $value = & $script:py -I -B $fpFile $newDeploy $database
    Assert-Native 'FINGERPRINT'
    return $value
}
function Assert-Ledger($fp, [string]$Label) {
    $t = ($fp | ConvertFrom-Json).tables
    if ($t.paper_accounts.rows -ne 1 -or $t.paper_orders.rows -ne 2 -or $t.paper_fills.rows -ne 2 -or $t.paper_positions.rows -ne 1) {
        throw "${Label}_LEDGER_FIXTURE_MISMATCH"
    }
}
$history = Join-Path $target 'var\history\v131.sqlite3'
$secret = Join-Path $target 'secrets\operator.dpapi'
$historyHash = (Get-FileHash -LiteralPath $history -Algorithm SHA256).Hash
$secretHash = (Get-FileHash -LiteralPath $secret -Algorithm SHA256).Hash
$legacyHash = (Get-FileHash -LiteralPath $legacy -Algorithm SHA256).Hash
$operatorBefore = Get-Content -LiteralPath (Join-Path $target 'operator-config.json') -Raw
Assert-Ledger (Get-Fingerprint) 'SEEDED'

# 1) A table that collides with the new migration: the update must fail and roll back
#    code, receipt, operator config and database (full profile: project reinstalled twice).
'import sqlite3, sys; c = sqlite3.connect(sys.argv[1]); c.execute("CREATE TABLE equity_sync_state(x)"); c.commit()' | & $py -I -B - $database
Assert-Native 'CONFLICT_FIXTURE'
$before = Get-Fingerprint
$null = Invoke-ExpectedFailure 'FORCED_MIGRATION_FAILURE' 'ROLLBACK_COMPLETE' @(
    '-I','-B',$newDeploy,'update','--root',$target,'--commit',$Commit,'--installed-commit',$OldCommit)
$after = Get-Fingerprint
if ($after -cne $before) { throw 'ROLLBACK_DATABASE_DIFFERS' }
Assert-Ledger $after 'ROLLBACK'
$receipt = Get-Content -LiteralPath (Join-Path $target 'install-receipt.json') -Raw | ConvertFrom-Json
if ($receipt.commit -cne $OldCommit) { throw 'ROLLBACK_RECEIPT_DIFFERS' }
if ((Get-Content -LiteralPath (Join-Path $target 'operator-config.json') -Raw) -cne $operatorBefore) { throw 'ROLLBACK_OPERATOR_DIFFERS' }
if ((Get-FileHash -LiteralPath $history -Algorithm SHA256).Hash -cne $historyHash) { throw 'ROLLBACK_CHANGED_V131' }
if ((Get-FileHash -LiteralPath $secret -Algorithm SHA256).Hash -cne $secretHash) { throw 'ROLLBACK_CHANGED_LOGIN_KEY' }
$verify = & $py -I -B (Join-Path $target 'scripts\windows_deploy.py') verify
Assert-Native 'ROLLBACK_VERIFY'
$verify | Out-Host
if (($verify -join "`n") -notmatch 'VERIFY_PASS') { throw 'ROLLBACK_VERIFY_FAILED' }
Write-Host 'UPDATE_ROLLBACK_PASS'

# 2) The real update through the one-command wrapper.
'import sqlite3, sys; c = sqlite3.connect(sys.argv[1]); c.execute("DROP TABLE equity_sync_state"); c.commit()' | & $py -I -B - $database
Assert-Native 'CONFLICT_CLEANUP'
$before = (Get-Fingerprint) | ConvertFrom-Json
$sha = (Get-FileHash -LiteralPath $Package -Algorithm SHA256).Hash
& (Join-Path $new 'scripts\apply_windows_package.ps1') -Package $Package -PackageSha256 $sha -Commit $Commit -InstalledCommit $OldCommit -InstallRoot $target
$afterRaw = Get-Fingerprint
$after = $afterRaw | ConvertFrom-Json
foreach ($table in $before.tables.PSObject.Properties.Name) {
    if ($table -eq 'schema_migrations') { continue }
    if ($after.tables.$table.sha256 -cne $before.tables.$table.sha256) { throw "UPDATE_CHANGED_TABLE_$table" }
}
Assert-Ledger $afterRaw 'UPDATE'
if ($after.schema_version -le $before.schema_version) { throw 'UPDATE_NOT_MIGRATED' }
if ((Get-FileHash -LiteralPath $history -Algorithm SHA256).Hash -cne $historyHash) { throw 'UPDATE_CHANGED_V131' }
if ((Get-FileHash -LiteralPath $secret -Algorithm SHA256).Hash -cne $secretHash) { throw 'UPDATE_CHANGED_LOGIN_KEY' }
if ((Get-FileHash -LiteralPath $legacy -Algorithm SHA256).Hash -cne $legacyHash) { throw 'UPDATE_CHANGED_SOURCE_ARCHIVE' }
$token = & (Join-Path $target 'scripts\start_windows.ps1') -ShowToken
if ($token -notmatch '^[A-Za-z0-9_-]{32,128}$') { throw 'UPDATE_LOGIN_KEY_NOT_READABLE' }
$token = $null
$receipt = Get-Content -LiteralPath (Join-Path $target 'install-receipt.json') -Raw | ConvertFrom-Json
if ($receipt.commit -cne $Commit -or $receipt.updated_from -cne $OldCommit -or
    $receipt.profile -ne $Profile -or $receipt.real_orders_allowed -ne $false) {
    throw 'UPDATE_RECEIPT_INVALID'
}
$operator = Get-Content -LiteralPath (Join-Path $target 'operator-config.json') -Raw | ConvertFrom-Json
if ($operator.schema -ne 'alodbe.operator_config.v5' -or -not $operator.binance_observations_approved -or
    $operator.binance_signal_source -ne 'etre_file' -or $operator.bealod_dynamic_watchlist -or
    $operator.binance_stream_approved -ne $false -or $operator.bealod_gecko_approved -ne $false -or
    $operator.bealod_dex_approved -ne $false -or $operator.equity_sync_approved -ne $false -or
    $operator.delayed_equity_feeds.Count -ne 0 -or $operator.real_orders_allowed -ne $false) {
    throw 'UPDATE_OPERATOR_CONFIG_INVALID'
}
$backups = @(Get-ChildItem -LiteralPath (Join-Path $target 'backups') -Directory)
if ($backups.Count -ne 2) { throw 'UPDATE_BACKUPS_MISSING' }
foreach ($b in $backups) {
    if (Test-Path -LiteralPath (Join-Path $b.FullName 'code\secrets')) { throw 'BACKUP_CONTAINS_SECRETS' }
    if (-not (Test-Path -LiteralPath (Join-Path $b.FullName 'alodbe.db'))) { throw 'BACKUP_DATABASE_MISSING' }
}
$verify = & $py -I -B (Join-Path $target 'scripts\windows_deploy.py') verify
Assert-Native 'UPDATE_VERIFY'
$verify | Out-Host
if (($verify -join "`n") -notmatch 'VERIFY_PASS') { throw 'UPDATE_VERIFY_FAILED' }
Write-Host 'UPDATE_DATA_PRESERVED_PASS'

# 3) The same release cannot be applied twice (expected refusal, consumed).
$null = Invoke-ExpectedFailure 'REPEATED_UPDATE' 'ALREADY_AT_THIS_RELEASE' @(
    '-I','-B',$newDeploy,'update','--root',$target,'--commit',$Commit,'--installed-commit',$Commit)

# 4) Combined full-profile tests in the UPDATED install (all research libraries required).
if ($Profile -eq 'full') {
    & $py -I -m pip install -e ((Join-Path $target 'backend') + '[dev]')
    Assert-Native 'UPDATED_TEST_DEPENDENCIES'
    & $py -I -m pip install --only-binary ':all:' --require-hashes -r (Join-Path $target 'backend\requirements\windows-py312-xgboost.lock')
    Assert-Native 'UPDATED_XGBOOST_WHEELS'
    $env:ALODBE_REQUIRE_XGBOOST_TESTS = '1'
    $env:ALODBE_REQUIRE_ML_TESTS = '1'
    $env:ALODBE_REQUIRE_QLIB_TESTS = '1'
    $env:ALODBE_REQUIRE_TORCH_TESTS = '1'
    $env:ALODBE_REQUIRE_SIMULATION = 'vectorbt,nautilus'
    Push-Location (Join-Path $target 'backend')
    try {
        & $py -I -m pytest -rs tests/test_supervised.py tests/test_external_simulation.py tests/test_auto_paper_e2e.py tests/test_training_isolation.py tests/test_migrations_legacy.py tests/test_windows_update.py tests/test_history_catalog.py tests/test_candles.py tests/test_binance_trend.py tests/test_bealod_scanner.py tests/test_equity_warmup.py tests/test_binance_stream.py tests/test_gecko_discovery.py tests/test_equity_replay.py tests/test_six_market_isolation.py tests/test_equity_sync.py tests/test_delayed_equity.py
        Assert-Native 'UPDATED_FULL_PROFILE_TESTS'
        & $py -I -m pip check
        Assert-Native 'UPDATED_DEPENDENCY_CHECK'
    } finally {
        Pop-Location
    }
    Write-Host 'UPDATED_FULL_PROFILE_PASS'
}

# 5) Operator tools of this release: stop (nothing runs), manual backup, then rollback to
#    the VPS release saved by the update. Nothing is deleted: a pre-rollback safety backup
#    keeps the migrated database.
$stopOut = & (Join-Path $target 'scripts\stop_windows.ps1') -InstallRoot $target
if (($stopOut -join "`n") -notmatch 'ALODBE_NOT_RUNNING') { throw 'STOP_SCRIPT_UNEXPECTED' }
$backupOut = & (Join-Path $target 'scripts\backup_windows.ps1') -InstallRoot $target
if (($backupOut -join "`n") -notmatch 'BACKUP_PASS') { throw 'MANUAL_BACKUP_FAILED' }
$updateBackup = Split-Path -Leaf ((Get-Content -LiteralPath (Join-Path $target 'install-receipt.json') -Raw | ConvertFrom-Json).update_backup)
$rollbackOut = & (Join-Path $target 'scripts\rollback_windows.ps1') -InstallRoot $target -Backup $updateBackup -RestoreDatabase
$rollbackOut | Out-Host
if (($rollbackOut -join "`n") -notmatch 'ROLLBACK_PASS') { throw 'OPERATOR_ROLLBACK_FAILED' }
$back = Get-Content -LiteralPath (Join-Path $target 'install-receipt.json') -Raw | ConvertFrom-Json
if ($back.commit -cne $OldCommit) { throw 'OPERATOR_ROLLBACK_WRONG_RELEASE' }
$safety = @(Get-ChildItem -LiteralPath (Join-Path $target 'backups') -Directory | Where-Object { $_.Name -like '*-pre-rollback-*' })
if ($safety.Count -ne 1 -or -not (Test-Path -LiteralPath (Join-Path $safety[0].FullName 'alodbe.db'))) { throw 'ROLLBACK_SAFETY_BACKUP_MISSING' }
$oldVerify = & $py -I -B (Join-Path $target 'scripts\windows_deploy.py') verify
Assert-Native 'ROLLBACK_VERIFY'
if (($oldVerify -join "`n") -notmatch 'VERIFY_PASS') { throw 'ROLLBACK_VERIFY_FAILED' }
Write-Host 'OPERATOR_ROLLBACK_PASS'
Write-Host 'WINDOWS_UPDATE_PASS'
exit 0
