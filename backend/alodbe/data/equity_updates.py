"""Incremental, operator-approved equity history imports into ALODBE's own database."""

from __future__ import annotations

import csv
import hashlib
import io
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from alodbe.core.clock import Clock
from alodbe.core.db import Database
from alodbe.data.base import (
    AdapterHealth,
    AdapterInfo,
    AdapterState,
    Candle,
    DataSourceAdapter,
    DataSourceError,
    Timeframe,
)
from alodbe.data.quality import QualityReport, assess_candles
from alodbe.markets.registry import MarketRegistry

EQUITY_MARKETS = ("bist", "nasdaq", "nyse", "xetra")
MAX_IMPORT_BYTES = 16 * 1024 * 1024
MAX_IMPORT_ROWS = 25_000
MAX_QUERY_ROWS = 100_000
BAR_FIELDS = ("open", "high", "low", "close", "volume")


def _utc(value: datetime) -> str:
    if value.utcoffset() is None:
        raise DataSourceError("equity_timestamp_requires_timezone")
    return value.astimezone(UTC).isoformat(timespec="microseconds")


@dataclass(frozen=True, slots=True)
class EquitySeries:
    market_id: str
    instrument_id: str
    timeframe: Timeframe
    source_id: str
    permission_ref: str
    price_basis: str

    def __post_init__(self) -> None:
        if self.market_id not in EQUITY_MARKETS:
            raise ValueError("unsupported_equity_market")
        if self.price_basis not in ("raw", "adjusted"):
            raise ValueError("explicit_price_basis_required")
        for value in (self.instrument_id, self.source_id, self.permission_ref):
            if not value.strip() or len(value) > 200 or value != value.strip():
                raise ValueError("invalid_series_metadata")


@dataclass(frozen=True, slots=True)
class ImportResult:
    applied: bool
    input_sha256: str
    new_rows: int
    unchanged_rows: int
    quality: QualityReport


def read_update_csv(path: Path, series: EquitySeries) -> tuple[list[Candle], str]:
    with path.open("rb") as fh:
        raw = fh.read(MAX_IMPORT_BYTES + 1)
    return decode_update_csv(raw, series)


def decode_update_csv(raw: bytes, series: EquitySeries) -> tuple[list[Candle], str]:
    if len(raw) > MAX_IMPORT_BYTES:
        raise DataSourceError("equity_import_file_too_large")
    candles: list[Candle] = []
    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""))
        if reader.fieldnames != ["open_time", *BAR_FIELDS]:
            raise DataSourceError("equity_import_header_mismatch")
        for row in reader:
            if len(candles) >= MAX_IMPORT_ROWS:
                raise DataSourceError("equity_import_row_limit")
            if None in row or any(v is None for v in row.values()):
                raise ValueError("malformed_row")
            stamp = datetime.fromisoformat(row["open_time"])
            _utc(stamp)
            values = [Decimal(row[key]) for key in BAR_FIELDS]
            if not all(v.is_finite() for v in values) or min(values[:4]) <= 0:
                raise ValueError("invalid_price_or_volume")
            candles.append(Candle(series.instrument_id, series.timeframe, stamp, *values))
    except (csv.Error, UnicodeError, InvalidOperation, ValueError, TypeError) as exc:
        raise DataSourceError("equity_import_invalid_csv") from exc
    return candles, hashlib.sha256(raw).hexdigest()


def import_update(
    db: Database,
    clock: Clock,
    path: Path,
    series: EquitySeries,
    *,
    apply: bool = False,
) -> ImportResult:
    """Validate a whole batch, reject conflicting history, and insert atomically.

    Dry-run opens a query-only transaction. The operator supplies a permission
    reference; the application cannot independently certify the legal permission.
    The target database must already have the ALODBE equity history migration.
    """
    if not db.path.is_file():
        raise DataSourceError("initialize_alodbe_database_first")
    candles, sha = read_update_csv(path, series)
    now = clock.now()
    engine = MarketRegistry().get(series.market_id)
    quality = assess_candles(candles, series.instrument_id, series.timeframe, now, engine)
    if not quality.structurally_valid:
        raise DataSourceError("equity_import_quality_rejected")

    with db.transaction() if apply else db.connection() as conn:
        if not apply:
            conn.execute("PRAGMA query_only = ON")
            conn.execute("BEGIN")
        new_rows, unchanged_rows = store_update_rows(conn, series, candles, sha, now, apply=apply)
    return ImportResult(apply, sha, new_rows, unchanged_rows, quality)


def store_update_rows(
    conn: sqlite3.Connection,
    series: EquitySeries,
    candles: list[Candle],
    sha: str,
    now: datetime,
    *,
    apply: bool,
) -> tuple[int, int]:
    """Store a validated batch inside its caller's transaction."""
    new_rows = unchanged_rows = 0
    existing = conn.execute(
        "SELECT * FROM equity_history_series WHERE market_id=? AND instrument_id=? AND timeframe=?",
        (series.market_id, series.instrument_id, series.timeframe.value),
    ).fetchone()
    series_id = existing["id"] if existing is not None else None
    if existing is not None:
        if (
            existing["source_id"],
            existing["permission_ref"],
            existing["price_basis"],
        ) != (series.source_id, series.permission_ref, series.price_basis):
            raise DataSourceError("equity_series_provenance_conflict")
    elif apply:
        result = conn.execute(
            "INSERT INTO equity_history_series "
            "(market_id,instrument_id,timeframe,source_id,permission_ref,price_basis) "
            "VALUES(?,?,?,?,?,?)",
            (
                series.market_id,
                series.instrument_id,
                series.timeframe.value,
                series.source_id,
                series.permission_ref,
                series.price_basis,
            ),
        )
        series_id = result.lastrowid
    for candle in candles:
        stamp = _utc(candle.open_time)
        values = tuple(getattr(candle, key) for key in BAR_FIELDS)
        old = (
            conn.execute(
                "SELECT open,high,low,close,volume FROM equity_history_bars "
                "WHERE series_id=? AND opened_utc=?",
                (series_id, stamp),
            ).fetchone()
            if series_id is not None
            else None
        )
        if old is not None:
            if tuple(Decimal(old[key]) for key in BAR_FIELDS) != values:
                raise DataSourceError("equity_history_conflict_no_overwrite")
            unchanged_rows += 1
            continue
        new_rows += 1
        if apply:
            conn.execute(
                "INSERT INTO equity_history_bars "
                "(series_id,opened_utc,open,high,low,close,volume,source_sha256,ingested_utc) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (series_id, stamp, *(str(v) for v in values), sha, _utc(now)),
            )
    return new_rows, unchanged_rows


class EquityUpdatesAdapter(DataSourceAdapter):
    def __init__(self, db: Database, market_id: str) -> None:
        if market_id not in EQUITY_MARKETS:
            raise ValueError("unsupported_equity_market")
        self._db = db
        self._market = market_id
        self.info = AdapterInfo(
            id=f"updates_{market_id}",
            name=f"Approved incremental history ({market_id})",
            markets=(market_id,),
            is_free=True,
            requires_network=False,
            description="Local approved imports; history only.",
        )

    def health(self) -> AdapterHealth:
        if not self.list_symbols():
            return AdapterHealth(AdapterState.NOT_CONFIGURED, "no_equity_update_rows")
        return AdapterHealth(AdapterState.READY, "historical_updates_only")

    def list_symbols(self) -> list[str]:
        with self._db.connection() as conn:
            return [
                row[0]
                for row in conn.execute(
                    "SELECT DISTINCT s.instrument_id FROM equity_history_series s "
                    "WHERE s.market_id=? AND EXISTS "
                    "(SELECT 1 FROM equity_history_bars b WHERE b.series_id=s.id) "
                    "ORDER BY s.instrument_id",
                    (self._market,),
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
        if limit is not None and not 1 <= limit <= MAX_QUERY_ROWS:
            raise DataSourceError("equity_history_invalid_limit")
        if start is not None and end is not None and _utc(start) > _utc(end):
            raise DataSourceError("equity_history_reversed_range")
        clauses = ["s.market_id=?", "s.instrument_id=?", "s.timeframe=?"]
        params: list[str | int] = [self._market, symbol, timeframe.value]
        if start is not None:
            clauses.append("b.opened_utc>=?")
            params.append(_utc(start))
        if end is not None:
            clauses.append("b.opened_utc<=?")
            params.append(_utc(end))
        params.append(limit if limit is not None else MAX_QUERY_ROWS + 1)
        sql = (
            "SELECT b.opened_utc,b.open,b.high,b.low,b.close,b.volume "
            "FROM equity_history_bars b JOIN equity_history_series s ON b.series_id=s.id WHERE "
            + " AND ".join(clauses)
            + " ORDER BY b.opened_utc DESC LIMIT ?"
        )
        with self._db.connection() as conn:
            rows = conn.execute(sql, params).fetchall()
        if len(rows) > MAX_QUERY_ROWS:
            raise DataSourceError("equity_history_query_limit_required")
        return [
            Candle(
                symbol,
                timeframe,
                datetime.fromisoformat(row["opened_utc"]),
                *(Decimal(row[key]) for key in BAR_FIELDS),
            )
            for row in reversed(rows)
        ]
