# CI only. Install the previous release, add fixture data, then update it in place:
# first a forced migration failure that must roll back, then a successful update.
# Every database here is an artificial fixture, never a copy of a user's data.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$OldPackage,
    [Parameter(Mandatory=$true)][ValidatePattern('^[0-9a-f]{64}$')][string]$OldCommit,
    [Parameter(Mandatory=$true)][string]$Package,
    [Parameter(Mandatory=$true)][ValidatePattern('^[0-9a-f]{64}$')][string]$Commit,
    [Parameter(Mandatory=$true)][string]$Python
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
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

$legacy = Join-Path $workspace 'legacy-fixture.sqlite3'
$code = @'
import sqlite3, sys
with sqlite3.connect(sys.argv[1]) as c:
    c.execute("CREATE TABLE bars(market TEXT,venue TEXT,instrument_id TEXT,interval TEXT,opened_utc INTEGER,open TEXT,high TEXT,low TEXT,close TEXT,volume TEXT,source TEXT,fetched_utc INTEGER)")
    for i in range(300):
        c.execute("INSERT INTO bars VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", ("BIST","XBIST","FIXTURE","1d",1704067200+86400*i,"100","101","99","100","1000","fixture",1704153600))
'@
$code | & $Python -I -B - $legacy
if ($LASTEXITCODE -ne 0) { throw 'LEGACY_FIXTURE_FAILED' }
& (Join-Path $old 'scripts\install_windows.ps1') -Commit $OldCommit -InstallRoot $target -Python $Python -Port $port -Profile core -LegacyV131 $legacy -ApproveBinanceObservations
$py = Join-Path $target '.venv\Scripts\python.exe'

# Fixture ledger rows in the installed (old) database.
$seed = @'
import sqlite3, sys
with sqlite3.connect(sys.argv[1]) as c:
    c.execute("INSERT INTO paper_accounts(name,market_id,currency,initial_cash,cash,fee_bps,created_at) VALUES('UPDATE FIXTURE','bist','TRY','100000','99000.5','10','2026-12-01T00:00:00Z')")
'@
$seed | & $py -I -B - (Join-Path $target 'var\alodbe.db')
if ($LASTEXITCODE -ne 0) { throw 'LEDGER_FIXTURE_FAILED' }
$fingerprint = @'
import importlib.util, json, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("d", sys.argv[1])
d = importlib.util.module_from_spec(spec); spec.loader.exec_module(d)
fp = d.database_fingerprint(Path(sys.argv[2]))
print(json.dumps(fp, sort_keys=True))
'@
$fpFile = Join-Path $workspace 'fingerprint.py'
Set-Content -LiteralPath $fpFile -Value $fingerprint -Encoding ascii
$newDeploy = Join-Path $new 'scripts\windows_deploy.py'
$database = Join-Path $target 'var\alodbe.db'
$history = Join-Path $target 'var\history\v131.sqlite3'
$secret = Join-Path $target 'secrets\operator.dpapi'
$historyHash = (Get-FileHash -LiteralPath $history -Algorithm SHA256).Hash
$secretHash = (Get-FileHash -LiteralPath $secret -Algorithm SHA256).Hash
$legacyHash = (Get-FileHash -LiteralPath $legacy -Algorithm SHA256).Hash

# 1) A table that collides with the new migration: the update must fail and roll back.
'import sqlite3, sys; c = sqlite3.connect(sys.argv[1]); c.execute("CREATE TABLE market_candles(x)"); c.commit()' | & $py -I -B - $database
$before = & $py -I -B $fpFile $newDeploy $database
$ErrorActionPreference = 'Continue'  # the expected failure writes to stderr
$failed = & $py -I -B $newDeploy update --root $target --commit $Commit --installed-commit $OldCommit 2>&1 | ForEach-Object { "$_" }
$exit = $LASTEXITCODE
$ErrorActionPreference = 'Stop'
$failed | Out-Host
if ($exit -eq 0) { throw 'FORCED_FAILURE_DID_NOT_FAIL' }
if (($failed -join "`n") -notmatch 'ROLLBACK_COMPLETE') { throw 'ROLLBACK_NOT_REPORTED' }
$after = & $py -I -B $fpFile $newDeploy $database
if ($after -cne $before) { throw 'ROLLBACK_DATABASE_DIFFERS' }
$receipt = Get-Content -LiteralPath (Join-Path $target 'install-receipt.json') -Raw | ConvertFrom-Json
if ($receipt.commit -cne $OldCommit) { throw 'ROLLBACK_RECEIPT_DIFFERS' }
$verify = & $py -I -B (Join-Path $target 'scripts\windows_deploy.py') verify
$verify | Out-Host
if ($LASTEXITCODE -ne 0 -or (($verify -join "`n") -notmatch 'VERIFY_PASS')) { throw 'ROLLBACK_VERIFY_FAILED' }
Write-Host 'UPDATE_ROLLBACK_PASS'

# 2) The real update through the one-command wrapper.
'import sqlite3, sys; c = sqlite3.connect(sys.argv[1]); c.execute("DROP TABLE market_candles"); c.commit()' | & $py -I -B - $database
$before = (& $py -I -B $fpFile $newDeploy $database) | ConvertFrom-Json
& (Join-Path $new 'scripts\update_windows.ps1') -Commit $Commit -InstalledCommit $OldCommit -InstallRoot $target
$after = (& $py -I -B $fpFile $newDeploy $database) | ConvertFrom-Json
foreach ($table in $before.tables.PSObject.Properties.Name) {
    if ($table -eq 'schema_migrations') { continue }
    if ($after.tables.$table.sha256 -cne $before.tables.$table.sha256) { throw "UPDATE_CHANGED_TABLE_$table" }
}
if ($after.tables.paper_accounts.rows -ne 1) { throw 'UPDATE_LEDGER_LOST' }
if ($after.schema_version -le $before.schema_version) { throw 'UPDATE_NOT_MIGRATED' }
if ((Get-FileHash -LiteralPath $history -Algorithm SHA256).Hash -cne $historyHash) { throw 'UPDATE_CHANGED_V131' }
if ((Get-FileHash -LiteralPath $secret -Algorithm SHA256).Hash -cne $secretHash) { throw 'UPDATE_CHANGED_LOGIN_KEY' }
if ((Get-FileHash -LiteralPath $legacy -Algorithm SHA256).Hash -cne $legacyHash) { throw 'UPDATE_CHANGED_SOURCE_ARCHIVE' }
$receipt = Get-Content -LiteralPath (Join-Path $target 'install-receipt.json') -Raw | ConvertFrom-Json
if ($receipt.commit -cne $Commit -or $receipt.updated_from -cne $OldCommit -or $receipt.real_orders_allowed -ne $false) {
    throw 'UPDATE_RECEIPT_INVALID'
}
$operator = Get-Content -LiteralPath (Join-Path $target 'operator-config.json') -Raw | ConvertFrom-Json
if ($operator.schema -ne 'alodbe.operator_config.v3' -or -not $operator.binance_observations_approved -or
    $operator.binance_signal_source -ne 'etre_file' -or $operator.bealod_dynamic_watchlist) {
    throw 'UPDATE_OPERATOR_CONFIG_INVALID'
}
$verify = & $py -I -B (Join-Path $target 'scripts\windows_deploy.py') verify
$verify | Out-Host
if ($LASTEXITCODE -ne 0 -or (($verify -join "`n") -notmatch 'VERIFY_PASS')) { throw 'UPDATE_VERIFY_FAILED' }
# The same release cannot be applied twice.
$ErrorActionPreference = 'Continue'  # the expected refusal writes to stderr
$repeated = & $py -I -B $newDeploy update --root $target --commit $Commit --installed-commit $Commit 2>&1 | ForEach-Object { "$_" }
$exit = $LASTEXITCODE
$ErrorActionPreference = 'Stop'
$repeated | Out-Host
if ($exit -eq 0 -or (($repeated -join "`n") -notmatch 'ALREADY_AT_THIS_RELEASE')) { throw 'REPEATED_UPDATE_NOT_REFUSED' }
Write-Host 'WINDOWS_UPDATE_PASS'
