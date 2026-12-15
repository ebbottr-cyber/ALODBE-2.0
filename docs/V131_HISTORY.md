# V131 historical data migration (offline; no deployment)

This procedure is for a later explicitly approved migration. Do not execute it on the
current VPS while developing. The new code does not open a legacy database at startup.

## Snapshot

With ALODBE's backend package installed in an isolated environment, run:

```powershell
python -m alodbe.data.snapshot_v131 --source "PATH_TO_EXISTING_V131_DATABASE" --data-dir "PATH_TO_NEW_ALODBE_VAR_DIRECTORY"
```

The source database is opened with SQLite mode=ro and query_only. SQLite's backup API
takes a consistent snapshot, including committed WAL data. The new archive is
`history/v131.sqlite3` inside the specified new data directory. Existing snapshots are
never overwritten. A same-filesystem hard link publishes the completed temporary
snapshot after a quick_check and schema validation; the destination filesystem must
support hard links (NTFS does). A source database that cannot be opened read-only is
rejected. Allow space for the copy and do not run concurrently with bulk training.
The snapshot and its database contents stay local; do not add them to GitHub.

## Historical adapter IDs

| Market | Adapter ID | Exact legacy market / venue |
|---|---|---|
| Binance USD-M | v131_binance_futures | BINANCE_FUTURES / USDM |
| BEALOD archive | v131_bealod_solana | SOLANA_DEXTERM_PRO / SOLANA |
| BIST | v131_bist | BIST / XBIST |
| NASDAQ | v131_nasdaq | US_EQUITIES / NASDAQ |
| NYSE | v131_nyse | US_EQUITIES / NYSE |
| XETRA | v131_xetra | XETRA / XETR |

Adapters read only from the new archive and retain exact instrument_id values.
Use list_symbols to discover IDs rather than guessing tickers. Historical candles
are queried with venue, market, instrument ID, interval and optional UTC range.
opened_utc is interpreted as Unix seconds. Invalid OHLCV, duplicate timestamps
within the requested result, invalid timestamps, and overlarge requests are rejected.
The full archive retains the legacy source and fetched_utc fields. Source permissions,
adjustment policies, actual historical coverage, instrument-to-symbol mappings and
closed-bar integrity still require verification before training or execution.

For CSV, place each market under var/csv/<market_id>/ and use csv_<market_id>.
The old unscoped csv adapter is research-only. A market-specific Academy model
cannot use another market's adapter.

Historical availability is NOT execution readiness. No quote source is automatically
configured by installing or importing an archive. Binance's read-only book ticker
provider is not registered by default; live source checks, authentication, margin
accounting and exchange filters remain required. No live order routing is allowed.
