# Windows Server 2022 — V2.0.012 isolated deployment candidate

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
- Internet access to PyPI and the official CPU PyTorch wheel index. The ZIP
  includes the built frontend, not the Python wheels; Node is not needed on
  the VPS. Package dependencies are not all pinned to exact versions.
- Conservative free-disk preflight: 12 GiB for full profile, 2 GiB for core,
  plus twice the legacy database and WAL size when importing. Actual download
  and installed sizes can vary.
- The archive hash and commit come from the successful CI run. Verify them
  independently before extracting. A hash/manifest detects corruption, not
  publisher authenticity; this is not a digitally signed installer.

## One install command

Download the artifact from the successful Windows deployment package job,
extract its inner ALODBE-2.0-Windows.zip to a fresh staging directory, and
check the ZIP SHA-256 against ALODBE-2.0-Windows.sha256. Set the expected commit
to the value in ALODBE-2.0-Windows.commit.

```powershell
$commit = '<exact 64-character CI commit>'
& .\scripts\install_windows.ps1 -Commit $commit -InstallRoot 'C:\ALODBE-2.0' -Profile full
```

The optional full profile installs all seven research/simulation libraries
in a fresh private venv, CPU PyTorch only. Profile core installs the core
runtime; no claim of installed research libraries is made. There is no
automatic fallback from failed full installation to core.

To copy the previously collected V131 data, add an explicit source:

```powershell
-LegacyV131 'C:\CyberbotDailyState\v61-paper-isolated\bulk-market-data-v131.sqlite3'
```

A read-only SQLite backup into the new var/history/v131.sqlite3 is created
and checked by the existing archive adapter. This is not a transfer of old
accounts or positions. If the actual legacy schema differs, installation
fails closed. Opening a WAL source read-only can still interact with SQLite
shared-memory sidecars; source tables are not updated. Archive coverage and
permission, adjusted price basis, and training suitability require their own
checks. Only specify -EtreStatusFile after confirming the existing ETRE
status report path. It is read-only and does not start or link ETRE risk.

## Start and stop

A successful installation leaves install-receipt.json with READY and a
stopped smoke-test backend. Obtain the operator credential locally, privately:

```powershell
& 'C:\ALODBE-2.0\scripts\start_windows.ps1' -ShowToken
```

Do not copy the credential into chat, GitHub, logs or URLs. The secret file
uses current-user Windows DPAPI; use the same Windows user to start the
backend. Start manually:

```powershell
& 'C:\ALODBE-2.0\scripts\start_windows.ps1'
```

Open the local panel at http://127.0.0.1:8710 (or chosen port). Ctrl+C stops
this foreground server. There is no automatic startup task, external listener,
firewall rule, reverse proxy, or remote mobile access change. Remote HTTPS/PWA
access needs a separate authorized proxy configuration.

## Failure and rollback

An occupied port, wrong commit, missing/corrupted package file, existing
installation root, failed dependency installation, incompatible V131 schema,
or failed authenticated HTTP smoke test blocks installation. A failed newly
created directory is preserved for diagnosis; never rerun over it. Select a
different new directory after reviewing the failure. Do not delete legacy
directories. Stop the new foreground process to revert to the previous
services, which were not changed. A successful install does not activate any
automatic paper strategy, market-data source, or live order path.

The CI smoke uses a disposable database, artificial historical fixture and
a temporary port. VPS RAM measurements, sustained load, real V131 data,
ETRE runtime identity/reconciliation, BEALOD size quotes and worker scheduling,
equity execution providers, actual historical training, office agents,
live valuation and automatic news remain deployment acceptance blockers.
