# Windows Server 2022 — V2.0.015 deployment and update candidate

An existing V2.0.014 install is **updated in place** (see
[In-place update from V2.0.014](#in-place-update-from-v20014)); a fresh install is
only for a new machine or a new, separate directory.

This is a fresh Paper/research terminal deployment, not a migration of active
bots. Do not stop, replace or delete existing Cyberbot, ETRE or Minimal AI
Office processes. GitHub CI builds a source/PWA ZIP for an exact SHA-256 commit
and uploads it only after the full-profile Windows installation test passes.

## Preconditions

- Windows Server 2022 x64, Python 3.12 (default C:\Python312\python.exe).
- The installation root must not exist. Use a dedicated directory, not a
  directory belonging to another service.
- Default loopback port 8710 must be free. Choose an explicit unused port for
  parallel validation if the old service owns 8710. The installer never frees
  a port by terminating a process or modifying a scheduled task.
- Internet access to PyPI. The full profile installs every package from
  `backend/requirements/windows-py312-full.lock` with exact versions and
  `pip --require-hashes` (217 packages; CPU PyTorch 2.10.0 from PyPI). All are
  wheels except `gym` 0.26.2 (required by pyqlib), which is built from source.
  The ZIP includes the built frontend; Node is not needed on the VPS.
- Conservative free-disk preflight: 12 GiB for full profile, 2 GiB for core,
  plus twice the legacy database and WAL size when importing.
- The archive hash and commit come from the successful CI run. Verify them
  independently before extracting. A hash/manifest detects corruption, not
  publisher authenticity; this is not a digitally signed installer.

## Read-only VPS preflight (before installing)

From the extracted staging directory, before anything is installed:

```powershell
& .\scripts\vps_preflight.ps1 -InstallRoot 'C:\ALODBE-2.0' -Port 8710
```

It only reads: OS build, logical CPUs, Job Object API, total/free RAM (with the
8 GB AI Office budget kept aside), free disk, that the install root does not
exist, Python 3.12, that the port is free, current listeners and the clock.
`-CheckNetwork` adds read-only TCP probes to PyPI. It starts, stops, writes and
configures nothing. It ends with `PREFLIGHT_PASS` or `PREFLIGHT_FAIL` and the
failed checks.

## One install command

Download the artifact from the successful Windows deployment package job,
extract its inner ALODBE-2.0-Windows.zip to a fresh staging directory, and
check the ZIP SHA-256 against ALODBE-2.0-Windows.sha256. Set the expected commit
to the value in ALODBE-2.0-Windows.commit. From the staging directory:

```powershell
& .\scripts\install_windows.ps1 -Commit '<exact 64-character CI commit>' -InstallRoot 'C:\ALODBE-2.0' -Port 8710 -Profile full
```

Every data source starts **off**. Operator-approved options (all optional):

| Option | Effect |
|---|---|
| `-ApproveBinanceObservations` | Public Binance bookTicker reads (no key, no orders) |
| `-ApproveSolanaObservations` | Public DEX Screener reads (no key, no wallet) |
| `-BealodWatchlist 'mint:pool:quoteMint,...'` | BEALOD watch list, at most 10 (needs Solana approval) |
| `-ApproveBealodSizeQuotes` | Public Jupiter sized quotes + Solana RPC slot time for BEALOD auto paper (needs Solana approval) |
| `-QuoteFeedMarkets 'bist,xetra'` | Equity markets with a licensed operator quote file at `var\feeds\<market>\quotes.json` |
| `-AutoPaperUniverse 'bist=THYAO,ASELS;nasdaq=AAPL'` | Equity symbols the auto paper workers may trade |
| `-EtreSignalFile 'C:\...\signal.json'` | ETRE signal contract file (`alodbe.etre_signal.v1`) for Binance auto paper |
| `-BealodAutoScan` | Background BEALOD observation scan (needs approval + watchlist) |
| `-OfficeHealthPort 8443 -OfficeCaFile 'C:\...\ca.pem'` | Existing AI Office HTTPS loopback health probe |
| `-OfficeReadToken` | Prompts (hidden input) for the AI Office read token; stored with DPAPI only |
| `-LegacyV131 '<path>'` | Copy the V131 history database (see below) |
| `-EtreStatusFile '<path>'` | Read-only ETRE status report |

The AI Office token is read from a hidden prompt, piped over stdin, stored in
`secrets\office_read.dpapi` (current-user DPAPI) and never written to a command
line, `operator-config.json`, logs or the receipt. It must differ from the
operator token. Office access is limited to `GET /api/office/snapshot`.

The full profile installs all seven research/simulation libraries in a fresh
private venv. Profile core installs the core runtime only. There is no
automatic fallback from a failed full installation to core.

### Automatic Paper trading

Installing or configuring a source never starts trading. Each market's worker
trades only Paper money and only after an operator activates it in the panel
(or `POST /api/auto-paper/<market>/activate` with the confirmation text
`AUTO PAPER <market> <account id>` and a note). Without a verified source a
market stays `BLOCKED` and names the missing link, for example
`etre_signal_contract_not_published`, `operator_quote_feed_missing` or
`bealod_size_quote_provider_not_configured`. `ALODBE_AUTO_PAPER_AUTOSTART`
(default **on**; the V2.0.014 text said off, which was wrong) restarts only
workers an operator had already activated, after a backend restart; it never
activates a market. Set it to `false` to keep every worker stopped after a
restart until it is activated again.

V2.0.015 operator choices (both off by default and after an update):

- `-BinanceSignalSource alodbe_trend_v1` (needs `-ApproveBinanceObservations`):
  ALODBE's own EMA20/50 trend rule on closed Binance USD-M candles. It is **not**
  ETRE: the original ETRE source is not in this repository and was not
  integrated. `etre_file` (default) keeps the operator's ETRE signal file.
  Symbols come from `-AutoPaperUniverse 'binance_futures=BTCUSDT,ETHUSDT'`
  (at most 10, `...USDT`).
- `-BealodDynamicWatchlist` (needs `-ApproveSolanaObservations`): the token
  scanner (DexScreener profiles/pairs + Solana RPC mint checks) feeds the
  BEALOD watchlist; held mints always stay on it. Unverifiable risks are
  reported, not hidden.

### V131 history

`-LegacyV131` copies the source database (and its WAL) **as bytes**, verifies
the copy is stable (hashes before/after; retried, then refused if a writer keeps
changing it), runs `quick_check` on the private copy and publishes
`var\history\v131.sqlite3` without overwriting. The source is never opened by
SQLite, so no `-shm`/`-journal` file is created next to it. A report with the
source hashes and directory listing before and after, rows per market/venue,
the market mapping and the duplicate-row count is written to
`var\history\v131.report.json` and printed. This is not a transfer of old
accounts or positions.

## Read-only verification after install

```powershell
& 'C:\ALODBE-2.0\scripts\verify_windows.ps1'
```

Writes nothing and starts nothing. Checks the manifest hashes, the receipt
(`real_orders_allowed: false`), the DPAPI operator token, `operator-config.json`,
`pip check`, and (full profile) imports of all research libraries with CPU-only
torch. If the backend is running it also checks that anonymous API calls get
401, the database identity, `real_orders_allowed: false` and reports the state,
reason and blocker of all six auto paper workers (read-only; nothing is
activated). Ends with `VERIFY_PASS`.

## In-place update from V2.0.014

Package: `ALODBE-2.0-V2.0.025-Windows.zip` from the successful CI run (Turkish guide: `docs/KURULUM_TR.md`), with
its `.sha256` and `.commit` files. Verify the hash first, extract it to a
staging directory **outside** `C:\ALODBE-2.0`, stop the backend (Ctrl+C), then:

```powershell
$installed = (Get-Content 'C:\ALODBE-2.0\install-receipt.json' -Raw | ConvertFrom-Json).commit
& '<staging>\scripts\update_windows.ps1' -Commit '<64-hex commit from the .commit file>' -InstalledCommit $installed
```

What it does, in order, and what it refuses:

1. Verifies the package manifest (SHA-256 of every file) and the **installed**
   release: receipt commit equals `-InstalledCommit` and every installed file
   matches the installed manifest. A file edited on the server, the same
   release twice, a changed dependency lock or a running backend (port in use)
   stops it before anything is written.
2. Backup to `C:\ALODBE-2.0\backups\<UTC time>-<old commit>`: the old code,
   `release-manifest.json`, `install-receipt.json`, `operator-config.json`
   and `var\alodbe.db` through the SQLite backup API (integrity-checked),
   with a `backup-manifest.json` of SHA-256 hashes. DPAPI secrets
   (`secrets\`, the login key) and `var\history` are not copied, moved or
   changed.
3. Replaces the code, reinstalls the project (no dependency changes), runs the
   new migration (schema 9: candle store, sync state, BEALOD candidates; only
   new tables) and checks every existing table's rows are byte-identical.
4. Writes the new receipt, rewrites `operator-config.json` as schema v3 with
   every V2.0.015 choice off, runs an authenticated smoke start with all
   sources off and no worker started, then re-checks the ledger row counts
   and that `var\history\v131.sqlite3` (size, mtime, bar count) is unchanged.
5. On any failure after the backup: restores the code, receipt, operator file
   and database from the backup, reinstalls the old project and re-verifies
   the old manifest (`ROLLBACK_COMPLETE`).

Windows CI runs this procedure on a full-profile install of the VPS release
(`fc808d04…1005`) with fixture ledger rows written by that release, including a
forced migration failure that must roll back, and then the combined
full-profile tests in the updated install.

Success ends with `UPDATE_PASS`. Nothing is activated: auto Paper remains an
explicit per-market operator action. Then run `verify_windows.ps1`, enable the
new choices with `configure_windows.ps1` if wanted, and start the backend.

Manual rollback after a successful update: stop the backend, extract the
V2.0.014 package and copy back the files under `backups\<stamp>\code`, then
restore `backups\<stamp>\alodbe.db` over `var\alodbe.db` (delete
`alodbe.db-wal` and `alodbe.db-shm` first). Paper trades made after the update
are lost by this; keep a copy of the V2.0.015 database before restoring.

## Change approved sources later

Stop the backend, then (switches left out are turned off):

```powershell
& 'C:\ALODBE-2.0\scripts\configure_windows.ps1' -ApproveSolanaObservations -BealodWatchlist '<mint>:<pool>:<quoteMint>' -KeepOfficeReadToken -OfficeHealthPort 8443 -OfficeCaFile '<ca.pem>'
```

## Start and stop

A successful installation leaves install-receipt.json with READY and a
stopped smoke-test backend (the smoke test always runs with every source off).
Obtain the operator credential locally, privately:

```powershell
& 'C:\ALODBE-2.0\scripts\start_windows.ps1' -ShowToken
```

Do not copy the credential into chat, GitHub, logs or URLs. Start manually:

```powershell
& 'C:\ALODBE-2.0\scripts\start_windows.ps1'
```

Open http://127.0.0.1:8710 (or the chosen port). Ctrl+C stops this foreground
server. There is no automatic startup task, external listener, firewall rule,
reverse proxy, or remote mobile access change. After a reboot the backend is
not running until started again; interrupted training jobs are marked
`interrupted_by_restart` at the next start.

## Resource limits on the VPS

Research work (training, simulation, large data-quality scans) runs one at a
time and is admitted only when measured free RAM is at least
`ALODBE_RESEARCH_MIN_RAM_MIB` (2048) and used RAM is below 85 %. Training runs in
a child process killed at `ALODBE_TRAINING_MAX_RSS_MIB` (4096 MiB peak) or
`ALODBE_TRAINING_TIMEOUT_S` (3600 s), and stopped if free RAM falls below half
the admission minimum. On Windows the training child runs inside a Job Object
with a process memory limit, kill-on-close and no breakaway, so the whole
process tree is bounded and terminated together; if the Job Object cannot be
created the job fails closed (`worker_job_object_unavailable`). These are measured on the VPS at run time; RAM is not
assumed. The AI Office's 8 GB is not reserved by ALODBE — the admission gate
only refuses new work when the host is short of memory.

## Failure and rollback

An occupied port, wrong commit, missing/corrupted package file, existing
installation root, failed dependency installation, invalid operator option,
incompatible V131 schema, or failed authenticated HTTP smoke test blocks
installation. A failed newly created directory is preserved for diagnosis;
never rerun over it.

Rollback (nothing else was changed, so this restores the previous state):

1. Stop the new foreground backend (Ctrl+C in its window).
2. Optionally rename the new directory, e.g.
   `Rename-Item 'C:\ALODBE-2.0' 'C:\ALODBE-2.0.rolled-back'`.
3. Old services, ports, scheduled tasks and databases were never modified;
   nothing has to be restored. Do not delete legacy directories.

Rolling back from V2.0.014 to an earlier ALODBE 2.0 install: V2.0.014 is
installed into a **new** directory, so the V2.0.013 directory and its
database stay untouched. Stop the V2.0.014 backend and start the old one again
with its own `start_windows.ps1`. Do not point an older version at a newer
database: migrations are not reversible. Correction: V2.0.014 and earlier do
**not** refuse a newer schema (an earlier text said they did); only V2.0.015
and later refuse a database newer than they know. Use the backup instead. An operator-config.json from V2.0.013 (schema v1) is upgraded in memory
with every new source off; a mint-only BEALOD watchlist must be reconfigured
as `mint:pool:quoteMint` entries.

A successful install does not activate any automatic paper strategy or live
order path. Per-market automatic Paper status and its blockers are shown on the
home page. Remaining deployment acceptance blockers: VPS RAM measurements under
load, real V131 data, ETRE runtime identity/central-risk link, BEALOD size
quotes and worker scheduling, equity execution quote providers, actual
historical training, AI Office agents, streaming valuation and news.
