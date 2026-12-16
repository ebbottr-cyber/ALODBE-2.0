"""V2.0.023 optimizer: causal indicators, sealed final test, honest decisions."""

import math
import random
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from alodbe.ai import optimizer as opt
from alodbe.core.resources import ResearchBlocked
from alodbe.data.base import (
    AdapterHealth,
    AdapterInfo,
    AdapterState,
    Candle,
    DataSourceAdapter,
    Timeframe,
)


def _walk(n, drift=0.0, vol=0.01, seed=1):
    rng = random.Random(seed)
    price, bars = 100.0, []
    for _ in range(n):
        o = price
        price *= math.exp(drift + rng.gauss(0, vol))
        hi, lo = max(o, price) * (1 + vol / 3), min(o, price) * (1 - vol / 3)
        bars.append(opt.Bar(o, hi, lo, price))
    return bars


@pytest.mark.parametrize("family", list(opt.FAMILIES))
def test_strategy_targets_are_causal(family):
    bars = _walk(600, seed=3)
    for params in opt.grid(family)[:3]:
        full = opt.FAMILIES[family][0](bars, params)
        for k in (250, 400, 599):
            assert opt.FAMILIES[family][0](bars[:k], params) == full[:k]


def test_final_test_window_never_influences_the_choice():
    bars = _walk(1200, drift=0.0004, seed=5)
    a = opt.optimize(bars, ["trend_following"], cost_per_side=0.0007, periods_per_year=252)
    test_start = a["final_test_window"][0]
    tampered = bars[:test_start] + _walk(len(bars) - test_start, drift=-0.003, seed=9)
    b = opt.optimize(tampered, ["trend_following"], cost_per_side=0.0007, periods_per_year=252)
    assert a["families"] == b["families"]  # same folds, same validation, same selection
    assert a["selected_params"] == b["selected_params"]
    assert a["final_test"] != b["final_test"]
    assert a["active_strategy_changed"] is False and a["activation"] == "operator_review_required"


def test_random_walk_is_not_accepted_and_report_is_complete():
    bars = _walk(1500, seed=11)
    r = opt.optimize(bars, list(opt.FAMILIES), cost_per_side=0.001, periods_per_year=252)
    assert r["decision"] == "REJECTED" and r["reasons"]
    assert set(r["families"]) == set(opt.FAMILIES)
    ft = r["final_test"]
    for key in ("candidate", "baseline", "cost_stress", "monte_carlo", "by_regime"):
        assert key in ft
    assert r["embargo_bars"] == opt.EMBARGO_BARS
    assert set(r["not_evaluated"]) == {"multi_timeframe", "ml_ensemble"}
    # Deterministic: the same input gives the same report.
    assert opt.optimize(bars, list(opt.FAMILIES), cost_per_side=0.001, periods_per_year=252) == r


def test_insufficient_history_is_blocked():
    r = opt.optimize(_walk(100), ["momentum"], cost_per_side=0.001, periods_per_year=252)
    assert r["decision"] == "BLOCKED"


def test_costs_and_stop_are_applied():
    bars = (
        [opt.Bar(100, 101, 99, 100)] * 30
        + [opt.Bar(100, 100, 80, 85)]
        + [opt.Bar(85, 86, 84, 85)] * 5
    )
    target = [1] * len(bars)
    trades = opt.backtest(bars, target, 0, len(bars), {"atr_stop": 2.0, "trailing": False}, 0.001)
    first = trades[0]
    assert first.ret < -0.02  # stopped out by the crash bar, with costs
    flat = opt.backtest(bars[:30], target[:30], 0, 30, {"atr_stop": 2.0, "trailing": False}, 0.001)
    assert flat[0].ret == pytest.approx(0.999 / 1.001 - 1)


class _Fixture(DataSourceAdapter):
    info = AdapterInfo("fixture_hist", "fixture", ("nasdaq",), True, False)

    def __init__(self, n):
        start = datetime(2018, 1, 1, tzinfo=UTC)
        self._candles = [
            Candle(
                "AAPL",
                Timeframe.D1,
                start + timedelta(days=i),
                *(Decimal(str(round(v, 6))) for v in (b.open, b.high, b.low, b.close)),
                Decimal(1000),
            )
            for i, b in enumerate(_walk(n, drift=0.0003, seed=2))
        ]

    def health(self):
        return AdapterHealth(AdapterState.READY)

    def list_symbols(self):
        return ["AAPL"]

    def fetch_candles(self, symbol, timeframe, start=None, end=None, limit=None):
        return self._candles[-limit:] if limit else list(self._candles)


def test_service_runs_under_the_research_gate_and_never_activates(services, client):
    services.data_sources.register(_Fixture(900))
    run = services.optimizations.submit("nasdaq", "AAPL", "fixture_hist", run_inline=True)
    assert run["status"] == "completed" and run["decision"] in ("CANDIDATE_BETTER", "REJECTED")
    assert run["progress"] == list(opt.FAMILIES)
    assert run["report"]["data"]["execution_price_source"] is False
    assert client.get(f"/api/academy/optimizations/{run['id']}").json()["id"] == run["id"]
    assert services.auto.get("nasdaq").status()["enabled"] is False
    # Training holds the single research slot: optimization must wait (409, nothing stored).
    token = services.research_gate.acquire("training")
    try:
        with pytest.raises(ResearchBlocked):
            services.optimizations.submit("nasdaq", "AAPL", "fixture_hist", run_inline=True)
        busy = client.post(
            "/api/academy/optimizations",
            json={"market_id": "nasdaq", "symbol": "AAPL", "adapter_id": "fixture_hist"},
        )
        assert busy.status_code == 409
    finally:
        services.research_gate.release(token)
    assert len(services.optimizations.list("nasdaq")) == 1
    missing = client.post(
        "/api/academy/optimizations",
        json={"market_id": "nasdaq", "symbol": "AAPL", "adapter_id": "nope"},
    )
    assert missing.status_code == 404
