"""Artificial fixture tests for actual external simulation libraries."""

import importlib.util
import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from alodbe.ai.simulation import reconcile
from alodbe.data.base import Candle, Timeframe
from alodbe.markets.equity_research import ReplayConfig, research

D = Decimal
CONFIG = ReplayConfig(D("10000"), D("1000"), D("10"), D("20"))


def sample_bars():
    start = datetime(2026, 1, 1, tzinfo=UTC)
    bars = []
    for i in range(120):
        p = D(100 + i if i < 60 else 160 - (i - 60))
        bars.append(Candle("ABC", Timeframe.D1, start + timedelta(days=i), p, p, p, p, D("10000")))
    return bars


def make_plan(services):
    bars = sample_bars()
    engine = services.markets.get("nasdaq")
    orders = []
    native = research(
        engine, "fixture", "ABC", bars, services.clock.now(), CONFIG, trade_plan=orders
    )
    timestamps = [b.open_time.isoformat() for b in bars]
    indices = {stamp: i for i, stamp in enumerate(timestamps)}
    assert [o["side"] for o in orders] == ["buy", "sell"]
    plan = {
        "timestamps": timestamps,
        "opens": [str(b.open) for b in bars],
        "closes": [str(b.close) for b in bars],
        "orders": [{**o, "index": indices[o["simulated_open_utc"]]} for o in orders],
        "currency": "USD",
        "initial_cash": "10000",
        "fee_rate": "0.001",
        "slippage_rate": "0.002",
    }
    return plan, native


def test_reconciliation_never_fabricates_missing_fills(services):
    plan, _ = make_plan(services)
    result = reconcile(
        "vectorbt",
        plan,
        {
            "fills": [],
            "library_version": "test_fixture",
            "execution_assumption": "test_fixture",
            "engine_ending_equity": "10000",
        },
    )
    assert result["reconciliation"] == "DIFFERENCE"
    assert result["mismatch_count"] == 2
    assert result["simulated_fills"] == 0
    assert result["execution_enabled"] is False


@pytest.mark.parametrize(
    ("engine_id", "module"), [("vectorbt", "vectorbt"), ("nautilus", "nautilus_trader")]
)
def test_real_external_replay(services, client, engine_id, module):
    if importlib.util.find_spec(module) is None:
        required = {e.strip() for e in os.environ.get("ALODBE_REQUIRE_SIMULATION", "").split(",")}
        if engine_id in required or "all" in required:
            pytest.fail(f"required simulation package missing: {module}")
        pytest.skip("optional simulation library not installed")
    plan, native = make_plan(services)
    root = services.settings.data_dir / "csv" / "nasdaq"
    root.mkdir(parents=True)
    lines = ["open_time,open,high,low,close,volume"]
    for b in sample_bars():
        lines.append(f"{b.open_time.isoformat()},{b.open},{b.high},{b.low},{b.close},{b.volume}")
    (root / "ABC_1d.csv").write_text("\n".join(lines), encoding="utf-8")
    response = client.get(
        "/api/markets/nasdaq/equity-research",
        params={
            "adapter_id": "csv_nasdaq",
            "symbol": "ABC",
            "initial_cash": "10000",
            "entry_budget": "1000",
            "fee_bps": "10",
            "slippage_bps": "20",
            "simulation_engine": engine_id,
        },
    )
    assert response.status_code == 200, response.text
    report = response.json()
    result = report["external_replay"]
    assert result["engine"] == engine_id
    assert result["library_version"]
    assert result["reconciliation"] == "MATCH", result
    assert result["planned_orders"] == result["simulated_fills"] == len(plan["orders"])
    assert result["execution_enabled"] is False
    assert result["liquidity_verified"] is False
    actual = D(result["ending_equity_from_fills"])
    expected = D(native["metrics"]["ending_equity_close_mark"])
    assert abs(actual - expected) <= D("0.02")
    assert report["metrics"] == native["metrics"]
    with services.db.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM paper_orders").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM paper_fills").fetchone()[0] == 0
