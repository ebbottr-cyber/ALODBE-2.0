"""V2.0.025: the six markets keep independent accounts, currencies, risk and workers.

FIXTURE tests (local database only, no network).
"""

from __future__ import annotations

from decimal import Decimal as D

from alodbe.core import safety
from alodbe.risk.models import RiskLimits

MARKETS = ("bealod_solana", "binance_futures", "bist", "nasdaq", "nyse", "xetra")
CURRENCY = {
    "bealod_solana": "USD",
    "binance_futures": "USDT",
    "bist": "TRY",
    "nasdaq": "USD",
    "nyse": "USD",
    "xetra": "EUR",
}


def test_each_market_has_its_own_account_currency_and_worker(services):
    accounts = {}
    for market in MARKETS:
        engine = services.markets.get(market)
        fee = D("30") if market == "bealod_solana" else D("10")
        accounts[market] = services.ledger.create_account(engine, f"acct-{market}", D("1000"), fee)
        assert accounts[market]["currency"] == CURRENCY[market]
    assert len({a["id"] for a in accounts.values()}) == 6
    workers = services.auto.workers
    assert set(workers) == set(MARKETS)
    assert len({id(w) for w in workers.values()}) == 6
    for market, worker in workers.items():
        assert worker.market_id == market
        assert worker.status()["real_orders_allowed"] is False


def test_risk_limits_are_per_market(services):
    before = {m: services.risk.get_limits(m) for m in MARKETS}
    engine = services.markets.get("bist")
    tighter = before["bist"].model_copy(update={"max_order_notional": D("123")})
    services.risk.set_limits(engine, tighter)
    after = {m: services.risk.get_limits(m) for m in MARKETS}
    assert after["bist"].max_order_notional == D("123")
    for m in MARKETS:
        if m != "bist":
            assert after[m] == before[m]
    assert isinstance(after["bist"], RiskLimits)


def test_real_orders_are_off_everywhere(client):
    assert safety.LIVE_TRADING_ENABLED is False
    overview = client.get("/api/auto-paper").json()
    assert overview["real_orders_allowed"] is False and overview["mode"] == "paper"
    observations = client.get("/api/data/observations").json()
    assert all(v["execution_enabled"] is False for v in observations.values())
    assert observations["binance_futures"]["stream"] == {"state": "NOT_APPROVED"}


def test_scoped_price_charts_in_all_six_markets(client, services):
    for market in MARKETS:
        directory = services.settings.data_dir / "csv" / market
        directory.mkdir(parents=True, exist_ok=True)
        symbol = market.upper()
        (directory / f"{symbol}_1d.csv").write_text(
            "open_time,open,high,low,close,volume\n"
            "2026-12-10T00:00:00Z,10,12,9,11,40\n"
            "2026-12-11T00:00:00Z,11,13,10,12,50\n"
        )
    for market in MARKETS:
        response = client.get("/api/data/chart-series", params={"market_id": market})
        assert response.status_code == 200
        options = response.json()["items"]
        assert options == [
            {
                "market_id": market,
                "adapter_id": f"csv_{market}",
                "symbol": market.upper(),
                "timeframe": "1d",
            }
        ]
        chart = client.get("/api/data/chart", params=options[0])
        assert chart.json()["currency"] == CURRENCY[market]
        assert [bar["c"] for bar in chart.json()["bars"]] == ["11", "12"]
        assert chart.json()["execution_price_source"] is False
    mismatch = client.get(
        "/api/data/chart",
        params={"market_id": "bist", "adapter_id": "csv_xetra", "symbol": "XETRA"},
    )
    assert mismatch.status_code == 422
