# Windows Server 2022 — V2.0.014 isolated deployment candidate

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
(default off) restarts already-activated workers at backend start.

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
with its own `start_windows.ps1`. Do not point an older version at a V2.0.014
database: migration 8 is not reversible, and the older code refuses a newer
schema. An operator-config.json from V2.0.013 (schema v1) is upgraded in memory
with every new source off; a mint-only BEALOD watchlist must be reconfigured
as `mint:pool:quoteMint` entries.

A successful install does not activate any automatic paper strategy or live
order path. Per-market automatic Paper status and its blockers are shown on the
home page. Remaining deployment acceptance blockers: VPS RAM measurements under
load, real V131 data, ETRE runtime identity/central-risk link, BEALOD size
quotes and worker scheduling, equity execution quote providers, actual
historical training, AI Office agents, streaming valuation and news.
