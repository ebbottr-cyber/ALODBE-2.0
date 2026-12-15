from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from alodbe.data.base import Candle, Timeframe
from alodbe.markets.equity_research import ReplayConfig, research

D = Decimal
CONFIG = ReplayConfig(D("10000"), D("1000"), D("10"), D("20"))


def series(count=55):
    start = datetime(2026, 1, 1, tzinfo=UTC)
    bars = []
    for i in range(count):
        price = D(100 + i)
        bars.append(
            Candle(
                "ABC",
                Timeframe.D1,
                start + timedelta(days=i),
                price,
                price + 1,
                price - 1,
                price,
                D("10000"),
            )
        )
    return bars


@pytest.mark.parametrize(
    ("market", "currency"),
    [("bist", "TRY"), ("nasdaq", "USD"), ("nyse", "USD"), ("xetra", "EUR")],
)
def test_replay_market_identity_and_next_bar_fill(services, clock, market, currency):
    engine = services.markets.get(market)
    bars = series()
    report = research(engine, "fixture", "ABC", bars, clock.now(), CONFIG)
    assert report["status"] == "RESEARCH_COMPLETE"
    assert report["currency"] == currency
    assert report["market_id"] == market
    assert report["latest_bias"] == "LONG_BIAS"
    assert report["execution_enabled"] is False
    assert report["coverage_verified"] is False
    assert report["corporate_actions_verified"] is False
    trade = report["recent_simulated_trades"][0]
    assert trade["signal_bar_open_utc"] == bars[49].open_time.isoformat()
    assert trade["simulated_open_utc"] == bars[50].open_time.isoformat()
    assert D(trade["simulated_price"]) == D("150.3")
    assert D(trade["quantity"]) == D("6")
    assert D(trade["fee"]) == D("0.9018")
    assert report["metrics"]["simulated_trade_count"] == 1
    with services.db.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM paper_orders").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM paper_fills").fetchone()[0] == 0


def test_future_prices_cannot_change_prior_fill(services, clock):
    engine = services.markets.get("nasdaq")
    bars = series()
    changed = [*bars[:-1], replace(bars[-1], close=D("1"), low=D("1"))]
    first = research(engine, "fixture", "ABC", bars, clock.now(), CONFIG)
    second = research(engine, "fixture", "ABC", changed, clock.now(), CONFIG)
    assert first["recent_simulated_trades"][0] == second["recent_simulated_trades"][0]
    assert first["dataset_sha256"] != second["dataset_sha256"]


def test_unclosed_duplicate_or_short_history_blocks_replay(services, clock):
    engine = services.markets.get("bist")
    bars = series()
    assert research(engine, "fixture", "ABC", bars[:50], clock.now(), CONFIG)["reason"] == (
        "INSUFFICIENT_CLOSED_DAILY_BARS"
    )
    duplicate = [*bars, bars[-1]]
    assert research(engine, "fixture", "ABC", duplicate, clock.now(), CONFIG)["reason"] == (
        "DATASET_QUALITY_REJECTED"
    )
    future = [*bars, replace(bars[-1], open_time=clock.now())]
    report = research(engine, "fixture", "ABC", future, clock.now(), CONFIG)
    assert report["status"] == "BLOCKED"
    assert report["metrics"] is None


def test_declining_market_does_not_open_shorts(services, clock):
    engine = services.markets.get("nyse")
    bars = []
    for i, bar in enumerate(series()):
        price = D(100 - i)
        bars.append(replace(bar, open=price, high=price, low=price, close=price))
    report = research(engine, "fixture", "ABC", bars, clock.now(), CONFIG)
    assert report["latest_bias"] == "FLAT_BIAS"
    assert report["metrics"]["simulated_trade_count"] == 0
    assert D(report["metrics"]["ending_cash"]) == CONFIG.initial_cash


def test_research_api_market_scope(client, services):
    root = services.settings.data_dir / "csv" / "nasdaq"
    root.mkdir(parents=True)
    text = "open_time,open,high,low,close,volume\n"
    for bar in series():
        text += f"{bar.open_time.isoformat()},{bar.open},{bar.high},"
        text += f"{bar.low},{bar.close},{bar.volume}\n"
    (root / "ABC_1d.csv").write_text(text, encoding="utf-8")
    params = {
        "adapter_id": "csv_nasdaq",
        "symbol": "ABC",
        "initial_cash": "10000",
        "entry_budget": "1000",
        "fee_bps": "10",
        "slippage_bps": "20",
    }
    response = client.get("/api/markets/nasdaq/equity-research", params=params)
    assert response.status_code == 200
    report = response.json()
    assert report["status"] == "RESEARCH_COMPLETE"
    assert report["sample_only"] is True
    assert report["metrics"]["simulated_trade_count"] == 1
    mismatch = client.get("/api/markets/nyse/equity-research", params=params)
    assert mismatch.status_code == 422
    bad_market = client.get("/api/markets/bealod_solana/equity-research", params=params)
    assert bad_market.status_code == 422
