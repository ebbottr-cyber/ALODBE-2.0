"""Public USD-M bookTicker snapshot book fed by a stream; transport wiring is separate.

The stream is its own source (``binance_usdm_book_ticker_ws``) with its own operator
approval, distinct from the REST bookTicker source. A price is kept only while the
connection is up: a disconnect clears every book, so a quote can never be served
from a dead stream. The exchange event time (``T``) is the observation time; the
local receive time is never used as the market time.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from threading import Lock

from alodbe.core.clock import Clock
from alodbe.data.base import DataSourceError
from alodbe.data.binance_quotes import _SYMBOL
from alodbe.data.quotes import ExecutionQuote

STREAM_SOURCE_ID = "binance_usdm_book_ticker_ws"
MAX_BOOKS = 256
MAX_FUTURE = timedelta(seconds=2)
MAX_AGE = timedelta(seconds=5)


class BinanceBookStream:
    source_id = STREAM_SOURCE_ID

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self._lock = Lock()
        self._books: dict[str, tuple[datetime, Decimal, Decimal, Decimal, Decimal]] = {}
        self._connected = False
        self._accepted = 0
        self._rejected = 0
        self._last_event_at: datetime | None = None
        self._connected_at: datetime | None = None

    def set_connected(self, connected: bool) -> None:
        with self._lock:
            self._books.clear()  # stale prices never survive a (re)connect or disconnect
            self._connected = connected
            self._connected_at = self.clock.now() if connected else None

    def _reject(self) -> bool:
        with self._lock:
            self._rejected += 1
        return False

    def ingest(self, event: object) -> bool:
        try:
            symbol = event["s"]  # type: ignore[index]
            if event["e"] != "bookTicker" or not _SYMBOL.fullmatch(symbol):  # type: ignore[index]
                return self._reject()
            stamp = event["T"]  # type: ignore[index]
            if type(stamp) is not int or stamp <= 0:
                return self._reject()
            observed = datetime.fromtimestamp(stamp / 1000, UTC)
            bid, ask, bid_qty, ask_qty = (
                Decimal(event[k])  # type: ignore[index]
                for k in ("b", "a", "B", "A")
            )
            if not all(v.is_finite() and v > 0 for v in (bid, ask, bid_qty, ask_qty)) or bid > ask:
                return self._reject()
            now = self.clock.now()
            if not -MAX_FUTURE <= now - observed <= MAX_AGE:
                return self._reject()
        except (KeyError, TypeError, ValueError, InvalidOperation, OverflowError, OSError):
            return self._reject()
        with self._lock:
            if not self._connected:
                self._rejected += 1
                return False
            old = self._books.get(symbol)
            if (old and observed < old[0]) or (
                len(self._books) >= MAX_BOOKS and symbol not in self._books
            ):
                self._rejected += 1
                return False
            self._books[symbol] = (observed, bid, ask, bid_qty, ask_qty)
            self._accepted += 1
            self._last_event_at = observed
        return True

    def quote(self, symbol: str, side: str) -> ExecutionQuote:
        if side not in ("buy", "sell"):
            raise DataSourceError("invalid_stream_side")
        with self._lock:
            book = self._books.get(symbol) if self._connected else None
        if book is None:
            raise DataSourceError("binance_stream_unavailable")
        observed, bid, ask, bid_qty, ask_qty = book
        now = self.clock.now()
        if not -MAX_FUTURE <= now - observed <= MAX_AGE:
            raise DataSourceError("binance_stream_stale")
        return ExecutionQuote(
            market_id="binance_futures",
            symbol=symbol,
            side=side,
            price=ask if side == "buy" else bid,
            available_quantity=ask_qty if side == "buy" else bid_qty,
            observed_at=min(observed, now),
            source_id=self.source_id,
        )

    def status(self) -> dict:
        now = self.clock.now()
        with self._lock:
            ages = {s: (now - b[0]).total_seconds() for s, b in self._books.items()}
            return {
                "source_id": self.source_id,
                "connected": self._connected,
                "connected_at": self._connected_at.isoformat() if self._connected_at else None,
                "books": len(self._books),
                "fresh_books": sum(1 for a in ages.values() if a <= MAX_AGE.total_seconds()),
                "max_book_age_seconds": max(ages.values()) if ages else None,
                "accepted_events": self._accepted,
                "rejected_events": self._rejected,
                "last_event_at": self._last_event_at.isoformat() if self._last_event_at else None,
            }
