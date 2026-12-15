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

from alodbe.data.base import DataSourceError
from alodbe.data.quotes import ExecutionQuote

BOOK_URL = "https://fapi.binance.com/fapi/v1/ticker/bookTicker"
MAX_RESPONSE_BYTES = 64 * 1024
_SYMBOL = re.compile(r"[A-Z0-9]{2,20}USDT")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _get_json(symbol: str) -> object:
    url = BOOK_URL + "?" + urlencode({"symbol": symbol})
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
    ) -> None:
        self._fetch = fetch
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._next_request = float("-inf")

    def quote(self, symbol: str, side: str) -> ExecutionQuote:
        if not _SYMBOL.fullmatch(symbol) or side not in ("buy", "sell"):
            raise DataSourceError("invalid_binance_quote_request")
        # Fail fast rather than accumulating waiting requests or retrying a rate limit.
        if not self._lock.acquire(blocking=False):
            raise DataSourceError("binance_quote_busy")
        try:
            if self._monotonic() < self._next_request:
                raise DataSourceError("binance_quote_rate_limited")
            self._next_request = self._monotonic() + 1
            try:
                payload = self._fetch(symbol)
            except HTTPError as exc:
                if exc.code in (418, 429):
                    # Remain conservative when the shared VPS IP is rate limited.
                    raw = exc.headers.get("Retry-After", "") if exc.headers else ""
                    wait = int(raw) if raw.isdigit() else 0
                    self._next_request = self._monotonic() + max(600, wait)
                raise DataSourceError(f"binance_http_{exc.code}") from exc
            except (OSError, ValueError) as exc:
                raise DataSourceError("binance_quote_unavailable") from exc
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
        return ExecutionQuote(
            market_id="binance_futures",
            symbol=symbol,
            side=side,
            price=ask if side == "buy" else bid,
            available_quantity=ask_qty if side == "buy" else bid_qty,
            observed_at=observed,
            source_id=self.source_id,
        )
