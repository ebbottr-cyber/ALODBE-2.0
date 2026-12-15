"""Operator-licensed local quote feed (equities), read-only, fail-closed.

ALODBE ships no equity real-time source: there is no free, licensed real-time feed
for BIST/NASDAQ/NYSE/XETRA that could be bundled. A market's auto paper trading
therefore stays BLOCKED until the operator (1) approves the market's feed in the
configuration (``ALODBE_QUOTE_FEED_MARKETS``) and (2) has a permitted bridge write
``<data_dir>/feeds/<market_id>/quotes.json``::

    {"schema": "alodbe.quote_feed.v1", "market_id": "nasdaq",
     "source_id": "vendor-x-level1", "permission_ref": "contract-123",
     "quotes": [{"symbol": "AAPL", "bid": "189.10", "ask": "189.12",
                 "bid_size": "300", "ask_size": "200",
                 "source_time": "2026-12-15T15:00:00.120Z"}]}

``source_time`` is the vendor's quote timestamp, never the file time. Each quote is
checked for identity, bid <= ask, spread, size, clock skew and age.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

from alodbe.core.clock import Clock
from alodbe.data.base import DataSourceError
from alodbe.data.quotes import MAX_QUOTE_AGE, ExecutionQuote

SCHEMA = "alodbe.quote_feed.v1"
MAX_FEED_BYTES = 1024 * 1024
MAX_CLOCK_SKEW = timedelta(seconds=2)
MAX_SPREAD_BPS = Decimal(200)
_SOURCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{1,99}")


def feed_path(data_dir: Path, market_id: str) -> Path:
    return data_dir / "feeds" / market_id / "quotes.json"


def _read(path: Path) -> bytes:
    from alodbe.markets.etre_bridge import _read_status_bytes

    return _read_status_bytes(path)


class OperatorQuoteFeed:
    def __init__(
        self,
        market_id: str,
        path: Path,
        clock: Clock,
        read: Callable[[Path], bytes] = _read,
    ) -> None:
        self.market_id = market_id
        self._path = path
        self._clock = clock
        self._read = read
        self.source_id = f"operator_feed:{market_id}"

    def _load(self) -> dict:
        try:
            raw = self._read(self._path)
        except FileNotFoundError:
            raise DataSourceError("operator_quote_feed_missing") from None
        except OSError as exc:
            raise DataSourceError("operator_quote_feed_unreadable") from exc
        if len(raw) > MAX_FEED_BYTES:
            raise DataSourceError("operator_quote_feed_too_large")
        try:
            payload = json.loads(raw, parse_float=Decimal)
        except ValueError as exc:
            raise DataSourceError("operator_quote_feed_invalid_json") from exc
        if not isinstance(payload, dict) or payload.get("schema") != SCHEMA:
            raise DataSourceError("operator_quote_feed_schema_mismatch")
        if payload.get("market_id") != self.market_id:
            raise DataSourceError("operator_quote_feed_market_mismatch")
        vendor = payload.get("source_id")
        permission = payload.get("permission_ref")
        if not isinstance(vendor, str) or not _SOURCE.fullmatch(vendor):
            raise DataSourceError("operator_quote_feed_source_identity_missing")
        if not isinstance(permission, str) or not permission.strip():
            raise DataSourceError("operator_quote_feed_permission_missing")
        if not isinstance(payload.get("quotes"), list):
            raise DataSourceError("operator_quote_feed_invalid")
        return payload

    def check(self) -> str | None:
        """Configuration blocker, or None if the feed file is present and well formed."""
        try:
            self._load()
        except DataSourceError as exc:
            return str(exc)
        return None

    def quote(self, symbol: str, side: str) -> ExecutionQuote:
        if side not in ("buy", "sell"):
            raise DataSourceError("invalid_quote_side")
        payload = self._load()
        rows = [q for q in payload["quotes"] if isinstance(q, dict) and q.get("symbol") == symbol]
        if len(rows) != 1:
            raise DataSourceError("operator_quote_missing_for_symbol")
        q = rows[0]
        try:
            bid, ask = Decimal(str(q["bid"])), Decimal(str(q["ask"]))
            bid_size, ask_size = Decimal(str(q["bid_size"])), Decimal(str(q["ask_size"]))
            observed = datetime.fromisoformat(str(q["source_time"]).replace("Z", "+00:00"))
        except (KeyError, ValueError, InvalidOperation) as exc:
            raise DataSourceError("operator_quote_invalid") from exc
        if not all(v.is_finite() and v > 0 for v in (bid, ask, bid_size, ask_size)):
            raise DataSourceError("operator_quote_invalid")
        if bid > ask:
            raise DataSourceError("operator_quote_crossed_book")
        if (ask - bid) / ((ask + bid) / 2) * 10000 > MAX_SPREAD_BPS:
            raise DataSourceError("operator_quote_spread_too_wide")
        if observed.utcoffset() is None:
            raise DataSourceError("quote_timestamp_missing_timezone")
        now = self._clock.now()
        if observed - now > MAX_CLOCK_SKEW:
            raise DataSourceError("quote_clock_skew_future")
        if now - observed > MAX_QUOTE_AGE:
            raise DataSourceError("quote_stale_or_future")
        # The vendor timestamp may lead the local clock by <= MAX_CLOCK_SKEW; never
        # store a future observation time.
        observed = min(observed, now)
        return ExecutionQuote(
            market_id=self.market_id,
            symbol=symbol,
            side=side,
            price=ask if side == "buy" else bid,
            available_quantity=ask_size if side == "buy" else bid_size,
            observed_at=observed,
            source_id=self.source_id,
        )


__all__ = ["OperatorQuoteFeed", "feed_path"]
