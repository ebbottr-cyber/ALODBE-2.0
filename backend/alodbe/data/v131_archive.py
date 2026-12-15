"""Read-only V131 history adapter for a local ALODBE-owned snapshot.

Instrument IDs are preserved verbatim. Historical bars are never execution quotes.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from alodbe.data.base import (
    AdapterHealth,
    AdapterInfo,
    AdapterState,
    Candle,
    DataSourceAdapter,
    DataSourceError,
    Timeframe,
)

V131_MARKETS = {
    "binance_futures": ("BINANCE_FUTURES", "USDM"),
    "bealod_solana": ("SOLANA_DEXTERM_PRO", "SOLANA"),
    "bist": ("BIST", "XBIST"),
    "nasdaq": ("US_EQUITIES", "NASDAQ"),
    "nyse": ("US_EQUITIES", "NYSE"),
    "xetra": ("XETRA", "XETR"),
}
REQUIRED_COLUMNS = {
    "market",
    "venue",
    "instrument_id",
    "interval",
    "opened_utc",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "source",
    "fetched_utc",
}
MAX_HISTORY_ROWS = 100_000
ARCHIVE_FILENAME = "v131.sqlite3"


@contextmanager
def open_read_only(path: Path) -> Iterator[sqlite3.Connection]:
    if not path.is_file():
        raise DataSourceError("v131_snapshot_missing")
    uri = path.resolve().as_uri() + "?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=5)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA query_only = ON")
            yield conn
    except sqlite3.Error as exc:
        raise DataSourceError("v131_snapshot_read_error") from exc


def verify_schema(conn: sqlite3.Connection) -> None:
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(bars)")}
    if not REQUIRED_COLUMNS <= columns:
        raise DataSourceError("v131_bars_schema_mismatch")


SIDE_FILES = ("-wal", "-shm", "-journal")
REPORT_FILENAME = "v131.report.json"


def _file_state(path: Path) -> dict[str, str | int | None]:
    if not path.exists():
        return {"exists": False, "sha256": None, "bytes": None}
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return {"exists": True, "sha256": digest.hexdigest(), "bytes": path.stat().st_size}


def _source_state(source: Path) -> dict:
    files = {"db": _file_state(source)}
    for suffix in SIDE_FILES:
        files[suffix] = _file_state(Path(str(source) + suffix))
    listing = sorted(p.name for p in source.parent.iterdir())
    return {"files": files, "directory_listing": listing}


def _stable_copy(source: Path, work: Path, attempts: int = 3) -> tuple[Path, dict]:
    """Byte-copy the database (and its WAL) without opening it with SQLite.

    A plain read cannot create ``-shm``/``-journal`` files or take locks in the source
    directory. If a writer changes the files during the copy, retry, then refuse.
    """
    for _ in range(attempts):
        before = _source_state(source)
        copy = work / "source.sqlite3"
        shutil.copyfile(source, copy)
        wal = Path(str(source) + "-wal")
        if wal.exists():
            shutil.copyfile(wal, Path(str(copy) + "-wal"))
        if _source_state(source) == before:
            return copy, before
        for leftover in (copy, Path(str(copy) + "-wal")):
            leftover.unlink(missing_ok=True)
    raise DataSourceError("v131_source_changing_during_copy")


def create_snapshot(source: Path, data_dir: Path) -> Path:
    """Take a consistent copy of a legacy database; publish only after integrity checks.

    The source is only read as bytes; SQLite opens the private working copy. The
    destination is fixed under the new app's data directory and is never overwritten.
    A before/after report proving the source was unchanged is written next to it.
    """
    source = Path(source).resolve(strict=True)
    target = Path(data_dir).resolve() / "history" / ARCHIVE_FILENAME
    report_path = target.parent / REPORT_FILENAME
    if source == target.resolve() or target.exists() or report_path.exists():
        raise FileExistsError("v131_snapshot_destination_exists")
    if source.parent == target.parent:
        raise ValueError("v131_source_must_not_be_in_destination_directory")
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".v131-", suffix=".sqlite3", dir=target.parent)
    os.close(fd)
    temp = Path(temp_name)
    try:
        with tempfile.TemporaryDirectory(prefix=".v131-work-", dir=target.parent) as work:
            copy, before = _stable_copy(source, Path(work))
            with closing(sqlite3.connect(copy)) as src:
                src.row_factory = sqlite3.Row
                if src.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise DataSourceError("v131_source_copy_integrity_failed")
                verify_schema(src)
                with closing(sqlite3.connect(temp)) as dst:
                    src.backup(dst, pages=512, sleep=0.0)
                    if dst.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                        raise DataSourceError("v131_snapshot_integrity_failed")
                    dst.execute("PRAGMA journal_mode = DELETE")
        with open_read_only(temp) as copy_conn:
            verify_schema(copy_conn)
            content = _content_report(copy_conn)
        after = _source_state(source)
        if after != before:
            raise DataSourceError("v131_source_changed_snapshot_not_published")
        report = {
            "schema": "alodbe.v131_snapshot_report.v1",
            "source": str(source),
            "source_before": before,
            "source_after": after,
            "source_unchanged": True,
            "source_opened_by_sqlite": False,
            "snapshot": str(target),
            "snapshot_sha256": _file_state(temp)["sha256"],
            "integrity_quick_check": "ok",
            **content,
            "execution_quotes": False,
        }
        with report_path.open("x", encoding="utf-8") as stream:
            json.dump(report, stream, indent=2, sort_keys=True)
        # Atomic, no-clobber publication on the same filesystem.
        os.link(temp, target)
        return target
    finally:
        temp.unlink(missing_ok=True)


def _content_report(conn: sqlite3.Connection) -> dict:
    """Row counts per mapped market, duplicates and timestamp ranges of the copy."""
    rows = {
        f"{r['market']}/{r['venue']}": {
            "rows": r["n"],
            "instruments": r["instruments"],
            "first_opened_utc": r["first"],
            "last_opened_utc": r["last"],
        }
        for r in conn.execute(
            "SELECT market, venue, COUNT(*) n, COUNT(DISTINCT instrument_id) instruments, "
            "MIN(opened_utc) first, MAX(opened_utc) last FROM bars GROUP BY market, venue"
        )
    }
    duplicates = conn.execute(
        "SELECT COALESCE(SUM(c - 1), 0) FROM (SELECT COUNT(*) c FROM bars "
        "GROUP BY market, venue, instrument_id, interval, opened_utc HAVING c > 1)"
    ).fetchone()[0]
    mapped = {f"{m}/{v}": market_id for market_id, (m, v) in V131_MARKETS.items()}
    return {
        "rows_by_market_venue": rows,
        "market_mapping": {key: mapped.get(key, "UNMAPPED_NOT_USED") for key in rows},
        "duplicate_bar_rows": duplicates,
        "gap_review": "per_series_via_/api/data/quality",
    }


class V131ArchiveAdapter(DataSourceAdapter):
    def __init__(self, path: Path, market_id: str) -> None:
        self._path = Path(path)
        self._market, self._venue = V131_MARKETS[market_id]
        self.info = AdapterInfo(
            id=f"v131_{market_id}",
            name=f"V131 archive ({market_id})",
            markets=(market_id,),
            is_free=True,
            requires_network=False,
            description="Historical SQLite snapshot, exact legacy instrument IDs; not live.",
        )

    def health(self) -> AdapterHealth:
        if not self._path.is_file():
            return AdapterHealth(AdapterState.NOT_CONFIGURED, "v131_snapshot_missing")
        try:
            with open_read_only(self._path) as conn:
                verify_schema(conn)
                row = conn.execute(
                    "SELECT 1 FROM bars WHERE market=? AND venue=? LIMIT 1",
                    (self._market, self._venue),
                ).fetchone()
        except DataSourceError as exc:
            return AdapterHealth(AdapterState.ERROR, str(exc))
        if row is None:
            return AdapterHealth(AdapterState.NOT_CONFIGURED, "v131_market_has_no_rows")
        return AdapterHealth(AdapterState.READY, "historical_snapshot_only")

    def list_symbols(self) -> list[str]:
        if not self._path.is_file():
            return []
        with open_read_only(self._path) as conn:
            verify_schema(conn)
            return [
                row[0]
                for row in conn.execute(
                    "SELECT DISTINCT instrument_id FROM bars WHERE market=? AND venue=? "
                    "ORDER BY instrument_id",
                    (self._market, self._venue),
                )
            ]

    def fetch_candles(
        self,
        symbol: str,
        timeframe: Timeframe,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int | None = None,
    ) -> list[Candle]:
        timeframe = Timeframe(timeframe)
        if not symbol.strip():
            raise DataSourceError("v131_instrument_id_required")
        if limit is not None and not 1 <= limit <= MAX_HISTORY_ROWS:
            raise DataSourceError("v131_invalid_history_limit")
        clauses = ["market=?", "venue=?", "instrument_id=?", "interval=?"]
        params: list[str | int | float] = [self._market, self._venue, symbol, timeframe.value]
        for bound, operator in ((start, ">="), (end, "<=")):
            if bound is not None:
                if bound.utcoffset() is None:
                    raise DataSourceError("v131_naive_time_bound")
                clauses.append(f"opened_utc{operator}?")
                params.append(bound.timestamp())
        if start is not None and end is not None and start > end:
            raise DataSourceError("v131_reversed_time_range")
        params.append(limit if limit is not None else MAX_HISTORY_ROWS + 1)
        query = (
            "SELECT opened_utc,open,high,low,close,volume FROM bars WHERE "
            + " AND ".join(clauses)
            + " ORDER BY opened_utc DESC LIMIT ?"
        )
        candles: list[Candle] = []
        seen: set[int] = set()
        with open_read_only(self._path) as conn:
            verify_schema(conn)
            for row in conn.execute(query, params):
                try:
                    stamp = row["opened_utc"]
                    if not isinstance(stamp, int) or not 0 < stamp < 10_000_000_000:
                        raise ValueError("invalid Unix seconds")
                    if stamp in seen:
                        raise ValueError("duplicate timestamp")
                    seen.add(stamp)
                    values = [
                        Decimal(str(row[key])) for key in ("open", "high", "low", "close", "volume")
                    ]
                    if not all(v.is_finite() for v in values) or min(values[:4]) <= 0:
                        raise ValueError("non-finite or non-positive price")
                    candles.append(
                        Candle(symbol, timeframe, datetime.fromtimestamp(stamp, UTC), *values)
                    )
                except (ValueError, InvalidOperation, TypeError, OverflowError, OSError) as exc:
                    raise DataSourceError("v131_invalid_bar") from exc
        if len(candles) > MAX_HISTORY_ROWS:
            raise DataSourceError("v131_history_limit_required")
        return list(reversed(candles))
