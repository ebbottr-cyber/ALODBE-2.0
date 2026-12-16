from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest

from alodbe.data.base import DataSourceError
from alodbe.data.binance_quotes import BinancePublicQuotes
from alodbe.data.quotes import ExecutionQuote, QuoteRegistry
from alodbe.markets.base import OrderRequest

D = Decimal


class FixtureProvider:
    source_id = "fixture"

    def __init__(self, quote):
        self.value = quote

    def quote(self, symbol, side):
        return self.value


def make_quote(clock):
    return ExecutionQuote("nasdaq", "AAPL", "buy", D("100"), D("5"), clock.now(), "fixture")


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("symbol", "MSFT", "quote_identity_mismatch"),
        ("market_id", "nyse", "quote_identity_mismatch"),
        ("side", "sell", "quote_identity_mismatch"),
        ("source_id", "other", "quote_source_mismatch"),
        ("price", D("0"), "invalid_quote_price"),
        ("price", D("NaN"), "invalid_quote_price"),
        ("available_quantity", D("0.5"), "insufficient_quoted_liquidity"),
    ],
)
def test_quote_registry_rejects_invalid_data(clock, field, value, reason):
    registry = QuoteRegistry(clock)
    provider = FixtureProvider(replace(make_quote(clock), **{field: value}))
    registry.register("nasdaq", provider)
    with pytest.raises(DataSourceError, match=reason):
        registry.resolve("nasdaq", "AAPL", "buy", D("1"))


@pytest.mark.parametrize("offset", [-16, 1])
def test_quote_registry_rejects_stale_or_future(clock, offset):
    registry = QuoteRegistry(clock)
    quote = replace(make_quote(clock), observed_at=clock.now() + timedelta(seconds=offset))
    registry.register("nasdaq", FixtureProvider(quote))
    with pytest.raises(DataSourceError, match="quote_stale_or_future"):
        registry.resolve("nasdaq", "AAPL", "buy", D("1"))


def test_expired_quote_cannot_fill(services, clock):
    engine = services.markets.get("nasdaq")
    account = services.ledger.create_account(engine, "quote", D("1000"), D("0"))
    quote = make_quote(clock)
    clock.set(clock.now() + timedelta(seconds=16))
    order = OrderRequest("AAPL", "buy", D("1"), quote.price, quote.source_id)
    with pytest.raises(DataSourceError, match="quote_stale_or_future"):
        services.ledger.place_order(account["id"], engine, order, quote=quote)
    assert services.ledger.orders(account["id"]) == []
    assert services.ledger.positions(account["id"]) == []


def book_payload(clock):
    return {
        "symbol": "BTCUSDT",
        "bidPrice": "100",
        "askPrice": "101",
        "bidQty": "2",
        "askQty": "3",
        "time": int(clock.now().timestamp() * 1000),
    }


@pytest.mark.parametrize(("side", "price", "qty"), [("buy", "101", "3"), ("sell", "100", "2")])
def test_binance_quote_uses_correct_book_side(clock, side, price, qty):
    provider = BinancePublicQuotes(fetch=lambda symbol: book_payload(clock))
    quote = provider.quote("BTCUSDT", side)
    assert quote.price == D(price)
    assert quote.available_quantity == D(qty)
    assert quote.observed_at == clock.now()
    assert quote.market_id == "binance_futures"


def test_binance_quote_rejects_crossed_book(clock):
    payload = book_payload(clock)
    payload["bidPrice"] = "102"
    provider = BinancePublicQuotes(fetch=lambda symbol: payload)
    with pytest.raises(DataSourceError, match="invalid_binance_order_book"):
        provider.quote("BTCUSDT", "buy")


def test_binance_quote_rejects_second_request_without_network(clock):
    calls = []

    def fetch(symbol):
        calls.append(symbol)
        return book_payload(clock)

    provider = BinancePublicQuotes(fetch=fetch, monotonic=lambda: 1.0)
    provider.quote("BTCUSDT", "buy")
    # V2.0.025: the same symbol inside 1 s reuses the snapshot (no request); any other
    # request inside the spacing window is still refused without network access.
    with pytest.raises(DataSourceError, match="binance_quote_rate_limited"):
        provider.quote("ETHUSDT", "buy")
    assert calls == ["BTCUSDT"]


def test_public_ledger_requires_quote(services):
    engine = services.markets.get("nasdaq")
    account = services.ledger.create_account(engine, "quote", D("1000"), D("0"))
    order = OrderRequest("AAPL", "buy", D("1"), D("100"), "unverified")
    with pytest.raises(DataSourceError, match="execution_quote_required"):
        services.ledger.place_order(account["id"], engine, order)
    assert services.ledger.orders(account["id"]) == []


def test_public_ledger_rejects_binance_even_with_valid_quote(services, clock):
    engine = services.markets.get("binance_futures")
    account = services.ledger.create_account(engine, "quote", D("1000"), D("0"))
    quote = ExecutionQuote(engine.id, "BTCUSDT", "buy", D("100"), D("5"), clock.now(), "fixture")
    order = OrderRequest("BTCUSDT", "buy", D("0.01"), quote.price, quote.source_id)
    with pytest.raises(DataSourceError, match="binance_execution_managed_by_etre"):
        services.ledger.place_order(account["id"], engine, order, quote=quote)
    assert services.ledger.orders(account["id"]) == []
