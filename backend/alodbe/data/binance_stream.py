"""Public USD-M bookTicker snapshot adapter; transport wiring is separate."""
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from threading import Lock

from alodbe.data.base import DataSourceError
from alodbe.data.quotes import ExecutionQuote
from alodbe.data.binance_quotes import _SYMBOL

class BinanceBookStream:
    source_id = "binance_usdm_book_ticker"

    def __init__(self, clock):
        self.clock = clock
        self._lock = Lock()
        self._books = {}
        self._connected = False

    def set_connected(self, connected: bool):
        with self._lock:
            self._books.clear()
            self._connected = connected

    def ingest(self, event):
        try:
            symbol = event["s"]
            if event["e"] != "bookTicker" or not _SYMBOL.fullmatch(symbol):
                return False
            stamp = event["T"]
            if type(stamp) is not int or stamp <= 0:
                return False
            observed = datetime.fromtimestamp(stamp / 1000, UTC)
            bid, ask, bid_qty, ask_qty = (Decimal(event[k]) for k in ("b", "a", "B", "A"))
            if not all(v.is_finite() and v > 0 for v in (bid, ask, bid_qty, ask_qty)) or bid > ask:
                return False
            now = self.clock.now()
            if not -timedelta(seconds=2) <= now - observed <= timedelta(seconds=5):
                return False
        except (KeyError, TypeError, ValueError, InvalidOperation, OverflowError, OSError):
            return False
        with self._lock:
            if not self._connected:
                return False
            old = self._books.get(symbol)
            if old and observed < old[0]:
                return False
            if len(self._books) >= 256 and symbol not in self._books:
                return False
            self._books[symbol] = (observed, bid, ask, bid_qty, ask_qty)
        return True

    def quote(self, symbol, side):
        if side not in ("buy", "sell"):
            raise DataSourceError("invalid_stream_side")
        with self._lock:
            book = self._books.get(symbol) if self._connected else None
        if book is None:
            raise DataSourceError("binance_stream_unavailable")
        observed, bid, ask, bid_qty, ask_qty = book
        now = self.clock.now()
        if not -timedelta(seconds=2) <= now - observed <= timedelta(seconds=5):
            raise DataSourceError("binance_stream_stale")
        return ExecutionQuote(market_id="binance_futures", symbol=symbol,
            side=side, price=ask if side == "buy" else bid,
            available_quantity=ask_qty if side == "buy" else bid_qty,
            observed_at=min(observed, now), source_id=self.source_id)
