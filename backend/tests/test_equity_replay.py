"""V2.0.025 equity REPLAY research: look-ahead, central risk sizing, isolation, metrics.

FIXTURE tests: bars are generated in the test; nothing is fetched from the network.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest

from alodbe.auto import equity_replay as er
from alodbe.data.base import AdapterHealth, AdapterInfo, AdapterState, Candle, DataSourceAdapter
from alodbe.data.base import Timeframe as TF
from alodbe.risk.models import RiskLimits

T0 = datetime(2024, 1, 1, 21, tzinfo=UTC)


def bars_from(closes, *, start=T0, step=timedelta(days=1), gap_at=None):
    out = []
    prev = D(str(closes[0]))
    at = start
    for i, c in enumerate(closes):
        c = D(str(c))
        o = prev
        out.append(
            {
                "time": at.isoformat(),
                "open": o,
                "high": max(o, c) * D("1.001"),
                "low": min(o, c) * D("0.999"),
                "close": c,
            }
        )
        prev = c
        at += step if i != gap_at else timedelta(days=10)
    return out


def trend(n=200, base=100.0, slope=0.4, wave=6.0, period=40):
    import math

    return [
        round(base + slope * i + wave * math.sin(2 * math.pi * i / period), 4) for i in range(n)
    ]


def test_signal_on_close_fills_at_next_open_and_no_look_ahead():
    bars = bars_from(trend())
    full = er.replay("nasdaq", bars)
    assert full["trades"], "fixture must trade"
    first = full["trades"][0]
    idx = next(i for i, b in enumerate(bars) if b["time"] == first["entry_at"])
    # the fill is the next bar's open (+ slippage), never the signal bar's close
    assert D(first["entry_price"]) == D(str(bars[idx]["open"])) * (1 + D(5) / 10000)
    # Changing everything after bar k must not change any decision made up to bar k.
    k = idx
    altered = bars[: k + 1] + bars_from([1.0] * 60, start=T0 + timedelta(days=k + 1))
    for b in altered[k + 1 :]:
        b["open"] = b["high"] = b["low"] = b["close"] = D("1")
    again = er.replay("nasdaq", altered)
    assert again["trades"][0]["entry_at"] == first["entry_at"]
    assert again["trades"][0]["entry_price"] == first["entry_price"]
    # a truncated history equals the prefix of the full one
    prefix = er.replay("nasdaq", bars[:k])
    assert prefix["trades"] == [] and prefix["pending_signal_at_end"] == "entry"


def test_sizing_follows_central_risk_not_all_in():
    bars = bars_from(trend())
    out = er.replay("nasdaq", bars)
    cfg = er.ReplayConfig()
    first = out["trades"][0]
    notional = D(first["quantity"]) * D(first["entry_price"])
    # 1 % risk at a 6 % stop => at most ~16.7 % of equity, never all-in
    assert notional <= cfg.initial_cash * D("0.01") / D("0.06")
    assert notional < cfg.initial_cash * D("0.5")
    # central limits cap the order further
    capped = er.replay("nasdaq", bars, limits=RiskLimits(max_order_notional=D("500")))
    assert D(capped["trades"][0]["quantity"]) * D(capped["trades"][0]["entry_price"]) <= 500
    # replay may not take more risk than the live worker
    with pytest.raises(ValueError, match="replay_risk_above_central_limit"):
        er.replay("nasdaq", bars, config=er.ReplayConfig(risk_per_trade=D("0.05")))


def test_risk_limits_block_entries_in_replay():
    bars = bars_from(trend())
    off = er.replay("nasdaq", bars, limits=RiskLimits(trading_enabled=False))
    assert off["trades"] == [] and off["entries_blocked"]["trading_disabled"] >= 1


def test_stop_gap_fills_at_open_and_costs_are_reported():
    closes = [100 + i * 0.5 for i in range(60)]
    bars = bars_from(closes)
    out = er.replay("xetra", bars)
    trade = out["trades"][0]
    entry_idx = next(i for i, b in enumerate(bars) if b["time"] == trade["entry_at"])
    crash_at = T0 + timedelta(days=len(bars))
    crash = {
        "time": crash_at.isoformat(),
        "open": D("80"),
        "high": D("81"),
        "low": D("79"),
        "close": D("80"),
    }
    out = er.replay("xetra", bars + [crash])
    closed = [t for t in out["trades"] if t["status"] == "closed"][0]
    assert closed["exit_reason"] in ("STOP_LOSS", "TRAILING_STOP") and entry_idx < len(bars)
    assert D(closed["exit_price"]) == D("80") * (1 - D(5) / 10000)  # gap: open, not stop
    assert D(closed["commission"]) > 0 and D(closed["slippage"]) > 0
    qty, entry = D(closed["quantity"]), D(closed["entry_price"])
    exit_ = D(closed["exit_price"])
    assert D(closed["net_pnl"]) == qty * exit_ - qty * entry - D(closed["commission"])


def test_trailing_stop_only_tightens():
    closes = [100 + i * 0.5 for i in range(60)] + [140, 150, 160, 150, 140]
    out = er.replay("nyse", bars_from(closes))
    reasons = {t["exit_reason"] for t in out["trades"]}
    assert reasons & {"TRAILING_STOP", "TAKE_PROFIT"}


def test_metrics_need_a_sufficient_sample():
    small = er.replay("bist", bars_from(trend(80)))
    assert small["metrics"]["sharpe"] is None
    assert small["metrics"]["ratio_note"] == "insufficient_sample"
    big = er.replay("bist", bars_from(trend(1500, wave=12, period=30)))
    m = big["metrics"]
    assert m["closed_trades"] >= er.MIN_RATIO_TRADES
    assert m["sharpe"] is not None and m["sortino"] is not None
    assert D(m["max_drawdown_pct"]) >= 0 and m["win_rate"] is not None
    assert big["mode"] == "REPLAY" and big["counts_as_live_performance"] is False


def test_gaps_and_corporate_actions_are_flagged():
    closes = trend(120)
    closes[90] = closes[89] / 2  # unadjusted 2:1 split look-alike
    out = er.replay("nasdaq", bars_from(closes, gap_at=60))
    dq = out["data_quality"]
    assert dq["status"] == "WARN" and dq["gap_count"] == 1
    assert dq["corporate_action_count"] >= 1


def test_results_are_reproducible():
    bars = bars_from(trend())
    a, b = er.replay("nasdaq", bars), er.replay("nasdaq", bars)
    assert a == b and len(a["input_sha256"]) == 64


@pytest.mark.parametrize(
    "bad",
    [
        {"time": "2024-01-01T00:00:00"},  # naive
        {"open": D("0")},
        {"high": D("1")},  # high below close
    ],
)
def test_invalid_bars_are_refused(bad):
    bars = bars_from(trend(60))
    bars[5] = {**bars[5], **bad}
    with pytest.raises(ValueError):
        er.replay("nasdaq", bars)
    with pytest.raises(ValueError, match="invalid_replay_bar_order"):
        er.replay("nasdaq", list(reversed(bars_from(trend(60)))))
    with pytest.raises(ValueError, match="unsupported_replay_market"):
        er.replay("binance_futures", bars_from(trend(60)))


class FixtureBars(DataSourceAdapter):
    def __init__(self, market):
        self.info = AdapterInfo(f"fixture_{market}", "fixture", (market,), True, False)
        self.calls = []

    def health(self):
        return AdapterHealth(AdapterState.READY)

    def list_symbols(self):
        return ["AAPL"]

    def fetch_candles(self, symbol, timeframe, start=None, end=None, limit=None):
        self.calls.append((symbol, timeframe, start, end))
        out = []
        for b in bars_from(trend()):
            at = datetime.fromisoformat(b["time"])
            if (start and at < start) or (end and at > end):
                continue
            out.append(
                Candle(symbol, timeframe, at, b["open"], b["high"], b["low"], b["close"], D(1000))
            )
        return out


LEDGER_TABLES = ("paper_accounts", "paper_orders", "paper_fills", "paper_positions")


def _counts(db):
    with db.connection() as conn:
        return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in LEDGER_TABLES}


def test_replay_service_is_isolated_from_live_ledger_per_market(services, client):
    for market in ("nasdaq", "xetra"):
        services.data_sources.register(FixtureBars(market))
    engine = services.markets.get("nasdaq")
    account = services.ledger.create_account(engine, "live", D("1000"), D("0"))
    before = _counts(services.db)
    limits_before = services.risk.get_limits("nasdaq")
    r = client.post(
        "/api/academy/replays",
        json={"market_id": "nasdaq", "symbol": "AAPL", "adapter_id": "fixture_nasdaq"},
    )
    assert r.status_code == 200, r.text
    run = r.json()
    assert run["status"] == "completed" and run["mode"] == "REPLAY"
    assert run["currency"] == "USD" and run["report"]["trades"]
    x = services.replays.run("xetra", "AAPL", "fixture_xetra")
    assert x["currency"] == "EUR" and x["market_id"] == "xetra"
    assert _counts(services.db) == before  # no account, order, fill or position
    assert services.ledger.get_account(account["id"])["cash"] == account["cash"]
    assert services.risk.get_limits("nasdaq") == limits_before  # read-only
    # dataset of another market is refused (separate simulation per market)
    bad = client.post(
        "/api/academy/replays",
        json={"market_id": "nyse", "symbol": "AAPL", "adapter_id": "fixture_nasdaq"},
    )
    assert bad.status_code == 409 and bad.json()["detail"] == "dataset_market_mismatch"
    assert (
        client.post(
            "/api/academy/replays",
            json={
                "market_id": "binance_futures",
                "symbol": "BTCUSDT",
                "adapter_id": "fixture_nasdaq",
            },
        ).status_code
        == 409
    )
    listing = client.get("/api/academy/replays", params={"market_id": "nasdaq"}).json()
    assert [r["id"] for r in listing] == [run["id"]]
    v2 = client.get("/api/academy/v2").json()
    assert v2["live_paper"] == []
    assert v2["replay"] and all(
        r["execution_mode"] == "REPLAY" and r["counts_as_live_performance"] is False
        for r in v2["replay"]
    )


def test_replay_date_range_and_timeframe(services):
    adapter = FixtureBars("bist")
    services.data_sources.register(adapter)
    start, end = T0 + timedelta(days=10), T0 + timedelta(days=150)
    run = services.replays.run("bist", "THYAO", "fixture_bist", "1d", start, end)
    assert adapter.calls[-1][2:] == (start, end) and adapter.calls[-1][1] == TF.D1
    assert run["report"]["first_bar"] >= start.isoformat()
    with pytest.raises(ValueError, match="unsupported_replay_timeframe"):
        services.replays.run("bist", "THYAO", "fixture_bist", "4h")
    short = services.replays.run(
        "bist", "THYAO", "fixture_bist", "1d", start, start + timedelta(days=20)
    )
    assert short["status"] == "failed" and short["error"] == "insufficient_replay_bars"


def test_replay_respects_research_gate(services):
    services.data_sources.register(FixtureBars("nyse"))
    token = services.research_gate.acquire("training")  # one research job at a time
    try:
        with pytest.raises(ValueError):
            services.replays.run("nyse", "IBM", "fixture_nyse")
    finally:
        services.research_gate.release(token)
    assert services.replays.run("nyse", "IBM", "fixture_nyse")["status"] == "completed"


def test_not_integrated_ai_tools_are_listed_honestly(client):
    rows = client.get("/api/ai/integrations/not-integrated").json()
    assert {r["id"] for r in rows} == {"xgboost", "freqai"}
    assert all(r["state"] == "NOT_INTEGRATED" for r in rows)
    ids = {i["id"] for i in client.get("/api/ai/integrations").json()}
    assert not ids & {"xgboost", "freqai"}


def test_chart_endpoint_serves_history_only(services, client):
    services.data_sources.register(FixtureBars("nasdaq"))
    r = client.get(
        "/api/data/chart",
        params={"market_id": "nasdaq", "adapter_id": "fixture_nasdaq", "symbol": "AAPL"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["price_kind"] == "HISTORY" and body["execution_price_source"] is False
    assert len(body["bars"]) == 200
    wrong = client.get(
        "/api/data/chart",
        params={"market_id": "nyse", "adapter_id": "fixture_nasdaq", "symbol": "AAPL"},
    )
    assert wrong.status_code == 422
