"""Stream-first Binance quotes with a guarded REST fallback.

The two inputs are separate sources with separate operator approvals; each quote
keeps the identity of the source that actually produced it (never relabelled). Only
"stream has no fresh book" falls back to REST; any other stream error is raised.
"""

from __future__ import annotations

import threading

from alodbe.data.base import DataSourceError
from alodbe.data.binance_quotes import BinancePublicQuotes
from alodbe.data.binance_stream import STREAM_SOURCE_ID

FALLBACK_REASONS = ("binance_stream_unavailable", "binance_stream_stale")


class BinanceHybridQuotes:
    source_id = "binance_usdm_hybrid"

    def __init__(self, stream, rest) -> None:
        if stream.source_id != STREAM_SOURCE_ID or rest.source_id != BinancePublicQuotes.source_id:
            raise ValueError("unexpected_binance_source")
        self.stream = stream
        self.rest = rest
        self.source_ids = frozenset((stream.source_id, rest.source_id))
        self._lock = threading.Lock()
        self.stream_quotes = 0
        self.rest_fallbacks = 0
        self.last_fallback_reason: str | None = None

    def quote(self, symbol, side):
        try:
            quote = self.stream.quote(symbol, side)
        except DataSourceError as exc:
            if str(exc) not in FALLBACK_REASONS:
                raise
            with self._lock:
                self.rest_fallbacks += 1
                self.last_fallback_reason = str(exc)
            return self.rest.quote(symbol, side)
        with self._lock:
            self.stream_quotes += 1
        return quote

    def status(self) -> dict:
        with self._lock:
            return {
                "source_ids": sorted(self.source_ids),
                "stream_quotes": self.stream_quotes,
                "rest_fallbacks": self.rest_fallbacks,
                "last_fallback_reason": self.last_fallback_reason,
            }
