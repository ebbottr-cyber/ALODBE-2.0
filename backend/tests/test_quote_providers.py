"""Quote providers: identity, source timestamps, skew, spread, size, rate limits."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from alodbe.core.clock import FixedClock
from alodbe.data.base import DataSourceError
from alodbe.data.binance_quotes import BinanceFundingHistory, BinancePublicQuotes
from alodbe.data.jupiter_quotes import JupiterSizedQuotes
from alodbe.data.operator_feed import OperatorQuoteFeed
from alodbe.markets.bealod_shadow import Watch

D = Decimal
NOW = datetime(2026, 12, 15, 15, 0, tzinfo=UTC)
MINT = "7GCihgDB8fe6KNjn2MYtkzZcRjQy3t9GHdC8uHYmW2hr"
PAIR = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
WSOL = "So11111111111111111111111111111111111111112"


def _feed(tmp_path, quotes, **top):
    path = tmp_path / "quotes.json"
    payload = {
        "schema": "alodbe.quote_feed.v1",
        "market_id": "nasdaq",
        "source_id": "vendor-l1",
        "permission_ref": "contract-1",
        "quotes": quotes,
        **top,
    }
    path.write_text(json.dumps(payload))
    return OperatorQuoteFeed("nasdaq", path, FixedClock(NOW), read=lambda p: p.read_bytes())


def _q(**kw):
    base = {
        "symbol": "AAPL",
        "bid": "100.00",
        "ask": "100.02",
        "bid_size": "300",
        "ask_size": "200",
        "source_time": (NOW - timedelta(seconds=1)).isoformat(),
    }
    return {**base, **kw}


def test_operator_feed_returns_side_correct_quote(tmp_path):
    feed = _feed(tmp_path, [_q()])
    assert feed.check() is None
    buy, sell = feed.quote("AAPL", "buy"), feed.quote("AAPL", "sell")
    assert (buy.price, buy.available_quantity) == (D("100.02"), D("200"))
    assert (sell.price, sell.available_quantity) == (D("100.00"), D("300"))
    assert buy.observed_at == NOW - timedelta(seconds=1)  # vendor time, not file time


@pytest.mark.parametrize(
    ("quote", "reason"),
    [
        (_q(source_time=(NOW - timedelta(seconds=30)).isoformat()), "quote_stale_or_future"),
        (_q(source_time=(NOW + timedelta(seconds=5)).isoformat()), "quote_clock_skew_future"),
        (_q(bid="101", ask="100"), "operator_quote_crossed_book"),
        (_q(bid="90", ask="100"), "operator_quote_spread_too_wide"),
        (_q(source_time="2026-12-15T15:00:00"), "quote_timestamp_missing_timezone"),
        (_q(ask_size="0"), "operator_quote_invalid"),
    ],
)
def test_operator_feed_rejects_bad_quotes(tmp_path, quote, reason):
    with pytest.raises(DataSourceError, match=reason):
        _feed(tmp_path, [quote]).quote("AAPL", "buy")


def test_operator_feed_requires_identity_and_permission(tmp_path):
    assert _feed(tmp_path, [_q()], permission_ref="").check() == (
        "operator_quote_feed_permission_missing"
    )
    assert _feed(tmp_path, [_q()], market_id="nyse").check() == (
        "operator_quote_feed_market_mismatch"
    )
    missing = OperatorQuoteFeed("nasdaq", tmp_path / "none.json", FixedClock(NOW))
    assert missing.check() == "operator_quote_feed_missing"


def test_binance_book_ticker_clock_skew_is_bounded():
    def payload(ms):
        return lambda _s: {
            "symbol": "BTCUSDT",
            "bidPrice": "50000",
            "askPrice": "50001",
            "bidQty": "1",
            "askQty": "2",
            "time": ms,
        }

    now_ms = int(NOW.timestamp() * 1000)
    ok = BinancePublicQuotes(fetch=payload(now_ms + 500), clock=FixedClock(NOW))
    assert ok.quote("BTCUSDT", "buy").observed_at == NOW  # 0.5s lead clamped
    ahead = BinancePublicQuotes(fetch=payload(now_ms + 10_000), clock=FixedClock(NOW))
    with pytest.raises(DataSourceError, match="quote_clock_skew_future"):
        ahead.quote("BTCUSDT", "sell")


def test_binance_funding_history_parses_settled_rates():
    t = int(NOW.timestamp() * 1000)
    rows = [
        {
            "symbol": "BTCUSDT",
            "fundingTime": t - 3_600_000,
            "fundingRate": "0.0001",
            "markPrice": "50000",
        },
        {"symbol": "BTCUSDT", "fundingTime": t, "fundingRate": "-0.0002", "markPrice": "49000"},
    ]
    provider = BinanceFundingHistory(fetch=lambda *_a, **_k: rows)
    out = provider.settlements("BTCUSDT", NOW - timedelta(minutes=30))
    assert out == [(NOW, D("-0.0002"), D("49000"))]
    with pytest.raises(DataSourceError, match="rate_limited"):
        provider.settlements("BTCUSDT", NOW - timedelta(minutes=30))


class _Rpc:
    def __init__(self, block_time=None):
        self.block_time = int(NOW.timestamp()) if block_time is None else block_time

    def __call__(self, method, params):
        if method == "getTokenSupply":
            return {"value": {"decimals": 6}}
        if method == "getBlockTime":
            return self.block_time
        raise AssertionError(method)


def _jup(route_pool=PAIR, impact="0.001", hops=1, out=99_000_000):
    def get(params):
        return {
            "inputMint": params["inputMint"],
            "outputMint": params["outputMint"],
            "inAmount": params["amount"],
            "outAmount": str(out),
            "priceImpactPct": impact,
            "contextSlot": 123456,
            "routePlan": [{"swapInfo": {"ammKey": route_pool}}] * hops,
        }

    return get


def test_jupiter_sized_quote_uses_slot_time_and_pool_identity():
    provider = JupiterSizedQuotes(get_quote=_jup(), rpc=_Rpc())
    q = provider.buy_quote(Watch(MINT, PAIR, USDC), D("99.2"))
    assert q.quantity == D("99") and q.observed_at == NOW  # chain block time of the slot
    assert q.average_price_usd == D("99.2") / D("99")
    assert q.quote_ref.startswith("slot:123456:") and q.source_id == provider.source_id


@pytest.mark.parametrize(
    ("kwargs", "watch_quote", "reason"),
    [
        ({"route_pool": WSOL}, USDC, "bealod_quote_pool_mismatch"),
        ({"hops": 2}, USDC, "bealod_quote_not_single_pool"),
        ({"impact": "0.05"}, USDC, "bealod_price_impact_too_high"),
        ({}, WSOL, "bealod_non_stable_quote_mint"),
    ],
)
def test_jupiter_rejects_unsafe_quotes(kwargs, watch_quote, reason):
    provider = JupiterSizedQuotes(get_quote=_jup(**kwargs), rpc=_Rpc())
    pair = PAIR if watch_quote == USDC else "4k3Dyjzvzp8eMZWUXbBCjEvwSkkk59S5iCNLY3QrkX6R"
    with pytest.raises(DataSourceError, match=reason):
        provider.buy_quote(Watch(MINT, pair, watch_quote), D("99"))


def test_jupiter_without_slot_time_is_not_a_market_time():
    provider = JupiterSizedQuotes(
        get_quote=_jup(),
        rpc=lambda m, p: None if m == "getBlockTime" else {"value": {"decimals": 6}},
    )
    with pytest.raises(DataSourceError, match="slot_time_unavailable"):
        provider.buy_quote(Watch(MINT, PAIR, USDC), D("99"))
