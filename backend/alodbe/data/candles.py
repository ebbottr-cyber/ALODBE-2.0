"""Central candle store and incremental updater (closed bars only, never quotes).

* ``CandleStore``: validated OHLCV rows in ``market_candles`` (one row per source,
  market, symbol, timeframe, open time). A re-delivered bar with the same values is a
  no-op; different values for an already stored closed bar are counted as conflicts
  and the first stored bar is kept, never silently overwritten.
* ``IncrementalUpdater``: per series, fetch from the last stored bar, keep only bars
  whose close time has passed, store, and persist progress, errors and the next
  allowed attempt (exponential backoff) in ``data_sync_state`` so a restart resumes
  where it stopped.
* Sources are free public endpoints with their own rate limits:
  ``BinanceKlines`` (USD-M ``/fapi/v1/klines``) and ``GeckoTerminalOhlcv`` (Solana pool
  OHLCV, keyless, attribution "Source: GeckoTerminal").

A candle is research / indicator data. Execution prices always come from a validated
quote (``alodbe.data.quotes``); nothing here is used as a fill price.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from alodbe.core.clock import Clock, utc_iso
from alodbe.core.db import Database
from alodbe.data.base import DataSourceError, Timeframe

SECONDS = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}
MAX_BACKOFF_SECONDS = 3600
MAX_RESPONSE_BYTES = 2 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class Bar:
    open_time: int  # Unix seconds, UTC
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    close_time: int


def validate_bar(bar: Bar, timeframe: str) -> str | None:
    """Reason the bar is invalid, or None."""
    values = (bar.open, bar.high, bar.low, bar.close)
    if not all(isinstance(v, Decimal) and v.is_finite() and v > 0 for v in values):
        return "non_positive_or_non_finite_price"
    if not (bar.volume.is_finite() and bar.volume >= 0):
        return "negative_volume"
    if bar.high < max(bar.open, bar.close, bar.low) or bar.low > min(bar.open, bar.close):
        return "ohlc_inconsistent"
    step = SECONDS[timeframe]
    if bar.open_time % step != 0 and timeframe != "1d":
        return "open_time_not_aligned"
    if not bar.open_time < bar.close_time <= bar.open_time + step:
        return "close_time_outside_period"
    return None


class CandleSource(Protocol):
    source_id: str
    market_id: str
    attribution: str | None

    def fetch(self, symbol: str, timeframe: str, since: int | None, limit: int) -> list[Bar]: ...


class CandleStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    def store(
        self, source_id: str, market_id: str, symbol: str, timeframe: str, bars: Iterable[Bar], now
    ) -> tuple[int, int, int]:
        """(inserted, unchanged, conflicts). Invalid bars raise before anything is written."""
        bars = list(bars)
        for bar in bars:
            reason = validate_bar(bar, timeframe)
            if reason:
                raise DataSourceError(f"invalid_candle:{reason}")
        inserted = unchanged = conflicts = 0
        stamp = utc_iso(now)
        with self.db.transaction() as conn:
            for bar in bars:
                values = tuple(str(v) for v in (bar.open, bar.high, bar.low, bar.close, bar.volume))
                existing = conn.execute(
                    "SELECT open,high,low,close,volume FROM market_candles WHERE source_id=? "
                    "AND market_id=? AND symbol=? AND timeframe=? AND open_time=?",
                    (source_id, market_id, symbol, timeframe, bar.open_time),
                ).fetchone()
                if existing is None:
                    conn.execute(
                        "INSERT INTO market_candles VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            source_id,
                            market_id,
                            symbol,
                            timeframe,
                            bar.open_time,
                            *values,
                            bar.close_time,
                            stamp,
                        ),
                    )
                    inserted += 1
                elif tuple(Decimal(x) for x in existing) == tuple(Decimal(x) for x in values):
                    unchanged += 1
                else:
                    conflicts += 1
        return inserted, unchanged, conflicts

    def latest_open_time(self, source_id, market_id, symbol, timeframe) -> int | None:
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT MAX(open_time) FROM market_candles WHERE source_id=? AND market_id=? "
                "AND symbol=? AND timeframe=?",
                (source_id, market_id, symbol, timeframe),
            ).fetchone()
        return row[0]

    def bars(self, source_id, market_id, symbol, timeframe, limit: int = 500) -> list[Bar]:
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM market_candles WHERE source_id=? AND market_id=? AND symbol=? "
                "AND timeframe=? ORDER BY open_time DESC LIMIT ?",
                (source_id, market_id, symbol, timeframe, limit),
            ).fetchall()
        return [
            Bar(
                r["open_time"],
                Decimal(r["open"]),
                Decimal(r["high"]),
                Decimal(r["low"]),
                Decimal(r["close"]),
                Decimal(r["volume"]),
                r["close_time"],
            )
            for r in reversed(rows)
        ]

    def gaps(self, source_id, market_id, symbol, timeframe) -> list[tuple[int, int]]:
        """Missing intraday periods between stored bars: (first missing, last missing)."""
        if timeframe == "1d":
            return []  # daily gaps depend on the exchange calendar; see data/quality.py
        step = SECONDS[timeframe]
        with self.db.connection() as conn:
            times = [
                r[0]
                for r in conn.execute(
                    "SELECT open_time FROM market_candles WHERE source_id=? AND market_id=? "
                    "AND symbol=? AND timeframe=? ORDER BY open_time",
                    (source_id, market_id, symbol, timeframe),
                )
            ]
        return [
            (a + step, b - step) for a, b in zip(times, times[1:], strict=False) if b - a > step
        ]


class IncrementalUpdater:
    def __init__(self, store: CandleStore, clock: Clock) -> None:
        self.store = store
        self.clock = clock
        self._lock = threading.Lock()

    def _state(self, conn, key) -> dict[str, Any] | None:
        row = conn.execute(
            "SELECT * FROM data_sync_state WHERE source_id=? AND market_id=? AND symbol=? "
            "AND timeframe=?",
            key,
        ).fetchone()
        return dict(row) if row else None

    def sync(self, source: CandleSource, symbol: str, timeframe: str, limit: int = 500) -> dict:
        """One incremental step. Returns the persisted state; never raises source errors."""
        Timeframe(timeframe)
        key = (source.source_id, source.market_id, symbol, timeframe)
        now = self.clock.now()
        with self._lock:
            with self.store.db.connection() as conn:
                state = self._state(conn, key) or {}
            due = state.get("next_attempt_at")
            if due and datetime.fromisoformat(due) > now:
                return {**state, "skipped": "backoff"}
            last = self.store.latest_open_time(*key)
            since = last + SECONDS[timeframe] if last is not None else None
            error = None
            inserted = conflicts = 0
            try:
                bars = source.fetch(symbol, timeframe, since, limit)
                cutoff = int(now.timestamp())
                closed = [b for b in bars if b.close_time <= cutoff]
                inserted, _, conflicts = self.store.store(*key, closed, now)
            except DataSourceError as exc:
                error = str(exc)
            errors = (state.get("consecutive_errors") or 0) + 1 if error else 0
            backoff = min(MAX_BACKOFF_SECONDS, 15 * 2 ** (errors - 1)) if error else 0
            next_attempt = utc_iso(now + timedelta(seconds=backoff)) if error else None
            newest = self.store.latest_open_time(*key)
            with self.store.db.transaction() as conn:
                conn.execute(
                    "INSERT INTO data_sync_state(source_id,market_id,symbol,timeframe,"
                    "last_open_time,last_success_at,last_attempt_at,last_error,"
                    "consecutive_errors,next_attempt_at,bars_stored,conflicts) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(source_id,market_id,symbol,"
                    "timeframe) DO UPDATE SET last_open_time=excluded.last_open_time,"
                    "last_success_at=COALESCE(excluded.last_success_at,last_success_at),"
                    "last_attempt_at=excluded.last_attempt_at,last_error=excluded.last_error,"
                    "consecutive_errors=excluded.consecutive_errors,"
                    "next_attempt_at=excluded.next_attempt_at,"
                    "bars_stored=bars_stored+excluded.bars_stored,"
                    "conflicts=conflicts+excluded.conflicts",
                    (
                        *key,
                        newest,
                        None if error else utc_iso(now),
                        utc_iso(now),
                        error,
                        errors,
                        next_attempt,
                        inserted,
                        conflicts,
                    ),
                )
                return {**self._state(conn, key), "inserted": inserted}

    def health(self, max_age: dict[str, int] | None = None) -> list[dict]:
        """Per-series freshness: the newest closed bar must be within two periods."""
        now = int(self.clock.now().timestamp())
        with self.store.db.connection() as conn:
            rows = [dict(r) for r in conn.execute("SELECT * FROM data_sync_state ORDER BY 1,2,3,4")]
        for row in rows:
            step = SECONDS[row["timeframe"]]
            limit = (max_age or {}).get(row["timeframe"], 2 * step)
            last = row["last_open_time"]
            row["fresh"] = last is not None and now - (last + step) <= limit
        return rows


# --------------------------------------------------------------------------- sources
class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _get_json(url: str) -> object:
    request = Request(url, headers={"Accept": "application/json"}, method="GET")
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    with opener.open(request, timeout=10) as response:
        raw = response.read(MAX_RESPONSE_BYTES + 1)
    if len(raw) > MAX_RESPONSE_BYTES:
        raise DataSourceError("candle_response_too_large")
    return json.loads(raw)


class _RateLimited:
    """Minimum spacing between requests plus a long pause after 418/429."""

    def __init__(
        self, spacing: float, monotonic: Callable[[], float], sleep: Callable[[float], None]
    ) -> None:
        self._spacing = spacing
        self._monotonic = monotonic
        self._sleep = sleep
        self._next = float("-inf")
        self._lock = threading.Lock()

    def call(self, prefix: str, fn: Callable[[], object]) -> object:
        with self._lock:
            wait = self._next - self._monotonic()
            if wait > self._spacing:  # paused after 418/429
                raise DataSourceError(f"{prefix}_rate_limited")
            if wait > 0:  # normal spacing: wait, do not fail the caller
                self._sleep(wait)
            self._next = self._monotonic() + self._spacing  # read after any sleep
        try:
            return fn()
        except HTTPError as exc:
            if exc.code in (418, 429):
                raw = exc.headers.get("Retry-After", "") if exc.headers else ""
                wait = int(raw) if raw.isdigit() else 0
                with self._lock:
                    self._next = self._monotonic() + max(600, wait)
            raise DataSourceError(f"{prefix}_http_{exc.code}") from exc
        except (OSError, ValueError) as exc:
            raise DataSourceError(f"{prefix}_unavailable") from exc


def _dec(value: object) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise DataSourceError("candle_value_type")
    try:
        result = Decimal(str(value))
    except InvalidOperation as exc:
        raise DataSourceError("candle_value_type") from exc
    return result


_BINANCE_SYMBOL = re.compile(r"[A-Z0-9]{2,20}USDT")


class BinanceKlines:
    """Binance USD-M public klines (no key). Weight 1–10 per request; spaced 1 s."""

    source_id = "binance_usdm_klines"
    market_id = "binance_futures"
    attribution = None
    URL = "https://fapi.binance.com/fapi/v1/klines"

    def __init__(
        self, fetch: Callable[[str], object] = _get_json, monotonic=time.monotonic, sleep=time.sleep
    ):
        self._fetch = fetch
        self._limit = _RateLimited(1.0, monotonic, sleep)

    def fetch(self, symbol: str, timeframe: str, since: int | None, limit: int) -> list[Bar]:
        if not _BINANCE_SYMBOL.fullmatch(symbol):
            raise DataSourceError("invalid_binance_symbol")
        params: dict[str, object] = {
            "symbol": symbol,
            "interval": timeframe,
            "limit": min(max(limit, 1), 1500),
        }
        if since is not None:
            params["startTime"] = since * 1000
        payload = self._limit.call(
            "binance_klines", lambda: self._fetch(self.URL + "?" + urlencode(params))
        )
        if not isinstance(payload, list):
            raise DataSourceError("invalid_binance_klines_payload")
        bars = []
        for row in payload:
            if not isinstance(row, list) or len(row) < 7:
                raise DataSourceError("invalid_binance_klines_payload")
            open_ms, close_ms = row[0], row[6]
            if not isinstance(open_ms, int) or not isinstance(close_ms, int):
                raise DataSourceError("invalid_binance_klines_payload")
            # Binance close time is the last millisecond of the period.
            bars.append(Bar(open_ms // 1000, *(_dec(v) for v in row[1:6]), (close_ms + 1) // 1000))
        return bars


_POOL = re.compile(r"[1-9A-HJ-NP-Za-km-z]{32,44}")
_GT_TIMEFRAME = {
    "1m": ("minute", 1),
    "5m": ("minute", 5),
    "15m": ("minute", 15),
    "1h": ("hour", 1),
    "4h": ("hour", 4),
    "1d": ("day", 1),
}


class GeckoTerminalOhlcv:
    """GeckoTerminal keyless pool OHLCV in USD (30 calls/min; spaced 2.5 s).

    The symbol is the pool address. Bars are aggregated trades of that pool, priced
    in USD by GeckoTerminal; attribution is required wherever they are displayed.
    """

    source_id = "geckoterminal_solana_ohlcv"
    market_id = "bealod_solana"
    attribution = "Source: GeckoTerminal"
    URL = "https://api.geckoterminal.com/api/v2/networks/solana/pools/{pool}/ohlcv/{unit}"

    def __init__(
        self, fetch: Callable[[str], object] = _get_json, monotonic=time.monotonic, sleep=time.sleep
    ):
        self._fetch = fetch
        self._limit = _RateLimited(2.5, monotonic, sleep)

    def fetch(self, symbol: str, timeframe: str, since: int | None, limit: int) -> list[Bar]:
        if not _POOL.fullmatch(symbol):
            raise DataSourceError("invalid_solana_pool")
        unit, aggregate = _GT_TIMEFRAME[timeframe]
        step = SECONDS[timeframe]
        params = {
            "aggregate": aggregate,
            "limit": min(max(limit, 1), 1000),
            "currency": "usd",
            "token": "base",
        }
        url = self.URL.format(pool=symbol, unit=unit) + "?" + urlencode(params)
        payload = self._limit.call("geckoterminal", lambda: self._fetch(url))
        try:
            rows = payload["data"]["attributes"]["ohlcv_list"]  # type: ignore[index]
        except (KeyError, TypeError) as exc:
            raise DataSourceError("invalid_geckoterminal_payload") from exc
        if not isinstance(rows, list):
            raise DataSourceError("invalid_geckoterminal_payload")
        bars = []
        for row in rows:
            if not isinstance(row, list) or len(row) < 6 or not isinstance(row[0], int):
                raise DataSourceError("invalid_geckoterminal_payload")
            if since is not None and row[0] < since:
                continue
            bars.append(Bar(row[0], *(_dec(v) for v in row[1:6]), row[0] + step))
        return sorted(bars, key=lambda b: b.open_time)


def utc_from_seconds(value: int) -> datetime:
    return datetime.fromtimestamp(value, UTC)


__all__ = [
    "Bar",
    "BinanceKlines",
    "CandleStore",
    "GeckoTerminalOhlcv",
    "IncrementalUpdater",
    "validate_bar",
]
