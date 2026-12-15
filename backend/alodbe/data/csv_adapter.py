"""Local CSV data adapter (offline, free).

Reads user-supplied historical candles from ``<root>/<SYMBOL>_<timeframe>.csv`` with the
header ``open_time,open,high,low,close,volume``. ``open_time`` is ISO-8601 or a UNIX
timestamp in seconds/milliseconds. Nothing is generated: if no file exists there is no data.
"""

from __future__ import annotations

import csv
import re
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

REQUIRED_COLUMNS = ("open_time", "open", "high", "low", "close", "volume")
MAX_CSV_BYTES = 32 * 1024 * 1024
MAX_CSV_ROWS = 100_000
_SYMBOL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")


def _parse_time(raw: str) -> datetime:
    raw = raw.strip()
    if raw.replace(".", "", 1).isdigit():
        value = float(raw)
        if value > 1e11:  # milliseconds
            value /= 1000.0
        return datetime.fromtimestamp(value, tz=UTC)
    dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


class CsvFileAdapter(DataSourceAdapter):
    def __init__(self, root: Path, markets: tuple[str, ...], adapter_id: str = "csv") -> None:
        self.root = Path(root)
        self.info = AdapterInfo(
            id=adapter_id,
            name="Local CSV files",
            markets=markets,
            is_free=True,
            requires_network=False,
            description=f"Reads <SYMBOL>_<tf>.csv from {self.root}",
        )

    def health(self) -> AdapterHealth:
        if not self.root.is_dir():
            return AdapterHealth(AdapterState.NOT_CONFIGURED, f"directory not found: {self.root}")
        count = len(self.list_symbols())
        if count == 0:
            return AdapterHealth(
                AdapterState.NOT_CONFIGURED, f"no <SYMBOL>_<tf>.csv in {self.root}"
            )
        return AdapterHealth(AdapterState.READY, f"{count} symbol(s)")

    def list_symbols(self) -> list[str]:
        if not self.root.is_dir():
            return []
        symbols = {p.stem.rsplit("_", 1)[0] for p in self.root.glob("*_*.csv")}
        return sorted(symbols)

    def fetch_candles(
        self,
        symbol: str,
        timeframe: Timeframe,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int | None = None,
    ) -> list[Candle]:
        if not _SYMBOL.fullmatch(symbol):
            raise DataSourceError("invalid_csv_symbol")
        if limit is not None and not 1 <= limit <= MAX_CSV_ROWS:
            raise DataSourceError("invalid_csv_limit")
        root = self.root.resolve()
        path = (root / f"{symbol}_{Timeframe(timeframe).value}.csv").resolve()
        if not path.is_relative_to(root):
            raise DataSourceError("csv_path_outside_root")
        if not path.is_file():
            raise DataSourceError(f"no data file for {symbol} {timeframe}: {path.name}")
        if path.stat().st_size > MAX_CSV_BYTES:
            raise DataSourceError("csv_file_too_large")
        candles: list[Candle] = []
        with path.open(newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            missing = [c for c in REQUIRED_COLUMNS if c not in (reader.fieldnames or [])]
            if missing:
                raise DataSourceError(f"{path.name}: missing columns {missing}")
            for lineno, row in enumerate(reader, start=2):
                if lineno - 1 > MAX_CSV_ROWS + 1:
                    raise DataSourceError("csv_row_limit")
                try:
                    candle = Candle(
                        symbol=symbol,
                        timeframe=Timeframe(timeframe),
                        open_time=_parse_time(row["open_time"]),
                        open=Decimal(row["open"]),
                        high=Decimal(row["high"]),
                        low=Decimal(row["low"]),
                        close=Decimal(row["close"]),
                        volume=Decimal(row["volume"]),
                    )
                except (InvalidOperation, ValueError, TypeError, OverflowError, OSError) as exc:
                    raise DataSourceError(f"{path.name}:{lineno}: {exc}") from exc
                if start and candle.open_time < start:
                    continue
                if end and candle.open_time > end:
                    continue
                candles.append(candle)
        candles.sort(key=lambda c: c.open_time)
        if limit is not None:
            candles = candles[-limit:]
        return candles
