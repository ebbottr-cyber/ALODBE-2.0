"""Server-owned execution quotes; historical candles are not execution prices."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Protocol

from alodbe.core.clock import Clock
from alodbe.data.base import DataSourceError

MAX_QUOTE_AGE = timedelta(seconds=15)


@dataclass(frozen=True, slots=True)
class ExecutionQuote:
    market_id: str
    symbol: str
    side: str
    price: Decimal
    available_quantity: Decimal
    observed_at: datetime
    source_id: str


class QuoteProvider(Protocol):
    source_id: str

    def quote(self, symbol: str, side: str) -> ExecutionQuote: ...


def validate_quote(
    quote: ExecutionQuote,
    market_id: str,
    symbol: str,
    side: str,
    quantity: Decimal,
    now: datetime,
) -> None:
    if (quote.market_id, quote.symbol, quote.side) != (market_id, symbol, side):
        raise DataSourceError("quote_identity_mismatch")
    if not quote.source_id or not quote.price.is_finite() or quote.price <= 0:
        raise DataSourceError("invalid_quote_price")
    if not quote.available_quantity.is_finite() or quote.available_quantity < quantity:
        raise DataSourceError("insufficient_quoted_liquidity")
    if quote.observed_at.utcoffset() is None:
        raise DataSourceError("quote_timestamp_missing_timezone")
    age = now - quote.observed_at
    if age < timedelta(0) or age > MAX_QUOTE_AGE:
        raise DataSourceError("quote_stale_or_future")


def provider_source_ids(provider: object) -> frozenset[str]:
    """Source identities a provider may legitimately return (a composite lists each)."""
    ids = getattr(provider, "source_ids", None)
    if ids:
        return frozenset(ids)
    return frozenset((provider.source_id,))  # type: ignore[attr-defined]


def check_quote_source(provider: object, quote: ExecutionQuote) -> None:
    if quote.source_id not in provider_source_ids(provider):
        raise DataSourceError("quote_source_mismatch")


class QuoteRegistry:
    """Only explicitly registered, server-controlled sources may supply a fill quote."""

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._providers: dict[str, QuoteProvider] = {}

    def is_configured(self, market_id: str) -> bool:
        return market_id in self._providers

    def register(self, market_id: str, provider: QuoteProvider) -> None:
        if market_id in self._providers:
            raise ValueError("quote provider already registered")
        self._providers[market_id] = provider

    def resolve(self, market_id: str, symbol: str, side: str, quantity: Decimal) -> ExecutionQuote:
        provider = self._providers.get(market_id)
        if provider is None:
            raise DataSourceError("execution_quote_source_not_configured")
        quote = provider.quote(symbol, side)
        check_quote_source(provider, quote)
        validate_quote(quote, market_id, symbol, side, quantity, self._clock.now())
        return quote
