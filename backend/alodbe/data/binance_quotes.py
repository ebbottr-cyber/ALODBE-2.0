"""Read-only Binance USD-M book ticker provider (not automatically enabled).

Source: Binance USD-M Futures public market-data REST documentation.
No account endpoint, API key, signing, order routing, or automatic retries.
Registration is a separate step after source permission and runtime checks.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from alodbe.core.clock import Clock
from alodbe.data.base import DataSourceError
from alodbe.data.quotes import ExecutionQuote

BOOK_URL = "https://fapi.binance.com/fapi/v1/ticker/bookTicker"
FUNDING_URL = "https://fapi.binance.com/fapi/v1/fundingRate"
MAX_CLOCK_SKEW = timedelta(seconds=2)
MAX_RESPONSE_BYTES = 64 * 1024
_SYMBOL = re.compile(r"[A-Z0-9]{2,20}USDT")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _get_json(symbol: str, base: str = BOOK_URL, **params: object) -> object:
    url = base + "?" + urlencode({"symbol": symbol, **params})
    request = Request(url, headers={"Accept": "application/json"}, method="GET")
    opener = build_opener(ProxyHandler({}), _NoRedirect())
    with opener.open(request, timeout=5) as response:
        raw = response.read(MAX_RESPONSE_BYTES + 1)
    if len(raw) > MAX_RESPONSE_BYTES:
        raise DataSourceError("binance_response_too_large")
    return json.loads(raw)


class BinancePublicQuotes:
    source_id = "binance_usdm_book_ticker"

    def __init__(
        self,
        fetch: Callable[[str], object] = _get_json,
        monotonic: Callable[[], float] = time.monotonic,
        clock: Clock | None = None,
    ) -> None:
        self._fetch = fetch
        self._monotonic = monotonic
        self._clock = clock
        self._lock = threading.Lock()
        self._next_request = float("-inf")
        self._cache: dict[str, tuple[float, object]] = {}

    def quote(self, symbol: str, side: str) -> ExecutionQuote:
        if not _SYMBOL.fullmatch(symbol) or side not in ("buy", "sell"):
            raise DataSourceError("invalid_binance_quote_request")
        # Serialize network access; reuse only very recent per-symbol snapshots.
        if not self._lock.acquire(blocking=False):
            raise DataSourceError("binance_quote_busy")
        try:
            now = self._monotonic()
            cached = self._cache.get(symbol)
            if cached is not None and 0 <= now - cached[0] <= 1:
                payload = cached[1]
            else:
                if now < self._next_request:
                    raise DataSourceError("binance_quote_rate_limited")
                self._next_request = now + 1
                try:
                    payload = self._fetch(symbol)
                except HTTPError as exc:
                    if exc.code in (418, 429):
                        raw = exc.headers.get("Retry-After", "") if exc.headers else ""
                        wait = int(raw) if raw.isdigit() else 0
                        self._next_request = self._monotonic() + max(600, wait)
                        self._cache.clear()
                    raise DataSourceError(f"binance_http_{exc.code}") from exc
                except (OSError, ValueError) as exc:
                    raise DataSourceError("binance_quote_unavailable") from exc
                if len(self._cache) >= 256:
                    self._cache.clear()
                self._cache[symbol] = (now, payload)
        finally:
            self._lock.release()

        if not isinstance(payload, dict) or payload.get("symbol") != symbol:
            raise DataSourceError("binance_quote_symbol_mismatch")
        try:
            bid = Decimal(payload["bidPrice"])
            ask = Decimal(payload["askPrice"])
            bid_qty = Decimal(payload["bidQty"])
            ask_qty = Decimal(payload["askQty"])
            timestamp = payload["time"]
            if not isinstance(timestamp, int) or isinstance(timestamp, bool) or timestamp <= 0:
                raise ValueError("invalid timestamp")
            observed = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=timestamp)
        except (KeyError, TypeError, ValueError, InvalidOperation, OverflowError) as exc:
            raise DataSourceError("invalid_binance_quote_payload") from exc
        if not all(v.is_finite() and v > 0 for v in (bid, ask, bid_qty, ask_qty)) or bid > ask:
            raise DataSourceError("invalid_binance_order_book")
        if self._clock is not None:
            now = self._clock.now()
            if observed - now > MAX_CLOCK_SKEW:
                raise DataSourceError("quote_clock_skew_future")
            observed = min(observed, now)  # bounded exchange clock lead
        return ExecutionQuote(
            market_id="binance_futures",
            symbol=symbol,
            side=side,
            price=ask if side == "buy" else bid,
            available_quantity=ask_qty if side == "buy" else bid_qty,
            observed_at=observed,
            source_id=self.source_id,
        )


class BinanceFundingHistory:
    """Public USD-M funding-rate history (settled rates only; no account endpoint)."""

    source_id = "binance_usdm_funding_rate"

    def __init__(
        self,
        fetch: Callable[..., object] = _get_json,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._fetch = fetch
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._next_request: dict[str, float] = {}

    def settlements(self, symbol: str, since: datetime) -> list[tuple[datetime, Decimal, Decimal]]:
        """(funding_time, rate, mark_price) settled after ``since``; at most one call/min."""
        if not _SYMBOL.fullmatch(symbol) or since.utcoffset() is None:
            raise DataSourceError("invalid_binance_funding_request")
        with self._lock:
            if self._monotonic() < self._next_request.get(symbol, float("-inf")):
                raise DataSourceError("binance_funding_rate_limited")
            self._next_request[symbol] = self._monotonic() + 60
        start = int(since.timestamp() * 1000) + 1
        try:
            payload = self._fetch(symbol, FUNDING_URL, startTime=start, limit=100)
        except HTTPError as exc:
            if exc.code in (418, 429):
                with self._lock:
                    self._next_request[symbol] = self._monotonic() + 600
            raise DataSourceError(f"binance_http_{exc.code}") from exc
        except (OSError, ValueError) as exc:
            raise DataSourceError("binance_funding_unavailable") from exc
        if not isinstance(payload, list) or len(payload) > 100:
            raise DataSourceError("invalid_binance_funding_payload")
        out = []
        for row in payload:
            try:
                if not isinstance(row, dict) or row.get("symbol") != symbol:
                    raise ValueError("symbol")
                stamp = row["fundingTime"]
                if not isinstance(stamp, int) or isinstance(stamp, bool) or stamp <= 0:
                    raise ValueError("time")
                rate = Decimal(str(row["fundingRate"]))
                mark = Decimal(str(row["markPrice"]))
            except (KeyError, TypeError, ValueError, InvalidOperation) as exc:
                raise DataSourceError("invalid_binance_funding_payload") from exc
            if not rate.is_finite() or not mark.is_finite() or mark <= 0:
                raise DataSourceError("invalid_binance_funding_payload")
            at = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=stamp)
            if at > since:
                out.append((at, rate, mark))
        return sorted(out)
