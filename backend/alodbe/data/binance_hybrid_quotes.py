"""Compose public quote providers; runtime registration requires source approval."""
from alodbe.data.base import DataSourceError


class BinanceHybridQuotes:
    source_id = "binance_usdm_book_ticker"

    def __init__(self, stream, rest):
        if stream.source_id != self.source_id or rest.source_id != self.source_id:
            raise ValueError("unexpected_binance_source")
        self.stream = stream
        self.rest = rest

    def quote(self, symbol, side):
        try:
            return self.stream.quote(symbol, side)
        except DataSourceError as exc:
            if str(exc) not in ("binance_stream_unavailable", "binance_stream_stale"):
                raise
        return self.rest.quote(symbol, side)
