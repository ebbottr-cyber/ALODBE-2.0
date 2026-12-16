"""ALODBE_TREND_V1 (independent of ETRE): rule, liquidation guard and paper E2E.

Bars and quotes are fixtures; nothing here is a real Binance price.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from alodbe.core.clock import FixedClock
from alodbe.data.candles import Bar, CandleStore
from alodbe.markets.binance_trend import STRATEGY_ID, evaluate, safe_leverage
from alodbe.risk.models import RiskLimits
from alodbe.services import build_services
from tests.test_auto_paper_e2e import FixtureQuotes, _activate, _orders, _trade

D = Decimal
H = 3600


def _series(start: int, closes: list[Decimal]) -> list[Bar]:
    return [
        Bar(start + i * H, c, c * D("1.004"), c * D("0.996"), c, D(100), start + (i + 1) * H)
        for i, c in enumerate(closes)
    ]


def _trend(n: int, slope: str, base: str = "100") -> list[Decimal]:
    return [D(base) + D(slope) * i for i in range(n)]


def test_rule_long_short_flat():
    up = evaluate(_series(0, _trend(220, "0.5")), "BTCUSDT", D(2))
    assert up.direction == "long" and up.regime == "trend_up"
    assert D("0.005") <= up.stop_pct <= D("0.06") and up.take_pct == 2 * up.stop_pct
    down = evaluate(_series(0, _trend(220, "-0.3", "200")), "BTCUSDT", D(2))
    assert down.direction == "short"
    # Up-trend, then one close below EMA20 while EMA20 is still above EMA50: flat.
    mixed = evaluate(_series(0, _trend(219, "0.5") + [D(200)]), "BTCUSDT", D(2))
    assert mixed.direction == "flat"
    assert up.signal_at == datetime.fromtimestamp(220 * H, UTC)


def test_leverage_is_capped_before_liquidation():
    assert safe_leverage(D("0.02"), D(5)) == 5  # 1 / (0.03 + 0.01) = 25
    assert safe_leverage(D("0.06"), D(5)) == 5  # 1 / 0.1 = 10
    assert safe_leverage(D("0.2"), D(5)) == 3  # 1 / 0.31
    assert safe_leverage(D("0.7"), D(5)) == 0  # stop beyond any safe liquidation distance


@pytest.fixture
def trend_services(settings):
    clock = FixedClock(datetime(2026, 12, 15, 15, 0, 5, tzinfo=UTC))
    settings = replace(
        settings,
        binance_signal_source="alodbe_trend_v1",
        auto_paper_universe=("binance_futures=BTCUSDT",),
    )
    services = build_services(settings, clock=clock)
    yield services, clock, settings
    services.close()


class FakeKlines:
    source_id, market_id, attribution = "binance_usdm_klines", "binance_futures", None

    def __init__(self, bars):
        self.bars = bars

    def fetch(self, symbol, timeframe, since, limit):
        return [b for b in self.bars if since is None or b.open_time >= since][-limit:]


def test_trend_worker_opens_and_exits_on_signal_without_duplicates(trend_services):
    services, clock, settings = trend_services
    worker = services.auto.get("binance_futures")
    assert worker.automation.strategy_id == STRATEGY_ID
    assert "binance_klines_source_not_approved" in worker.automation.blockers()
    engine = services.markets.get("binance_futures")
    services.risk.set_limits(
        engine,
        RiskLimits(
            max_leverage=D(5),
            allow_short=True,
            max_order_notional=D(5000),
            max_position_notional=D(5000),
            max_market_exposure=D(10000),
        ),
    )
    now = int(clock.now().timestamp())
    start = now // H * H - 220 * H
    bars = _series(start, _trend(220, "0.5", "50000"))
    klines = FakeKlines(bars)
    worker.automation.signals._source = klines
    quotes = FixtureQuotes("binance_futures", clock)
    worker.automation.provider = quotes
    account_id = _activate(services, "binance_futures", "10000", "4")
    quotes.set("BTCUSDT", "50109", "50110")
    assert worker.automation.blockers() == []
    worker.run_cycle()
    trade = _trade(services, account_id)
    assert trade["direction"] == "long" and trade["strategy_id"] == STRATEGY_ID
    assert worker.status()["last_signal"].startswith("BTCUSDT:long")
    stored = CandleStore(services.db).bars(
        "binance_usdm_klines", "binance_futures", "BTCUSDT", "1h"
    )
    assert len(stored) == 220  # warmup from the central store, closed bars only
    n_orders = len(_orders(services, account_id))
    worker.run_cycle()  # same closed bar, same signal: nothing new
    assert len(_orders(services, account_id)) == n_orders

    # Next hour: a sharp drop below EMA20 makes the rule flat -> SIGNAL_EXIT or stop.
    clock.set(clock.now() + timedelta(hours=1))
    klines.bars = bars + _series(start + 220 * H, [D("50050")])
    quotes.set("BTCUSDT", "50040", "50041")
    worker.run_cycle()
    trade = _trade(services, account_id)
    assert trade["status"] == "closed" and trade["exit_reason"] in ("SIGNAL_EXIT", "STOP_LOSS")
    assert D(trade["net_pnl"]) == D(trade["gross_pnl"]) - D(trade["entry_fee"]) - D(
        trade["exit_fee"]
    ) + D(trade["funding"] or 0)


def test_trend_stale_bars_hold(trend_services):
    services, clock, _ = trend_services
    signals = services.auto.get("binance_futures").automation.signals
    old = int(clock.now().timestamp()) // H * H - 400 * H
    signals._source = FakeKlines(_series(old, _trend(220, "0.5")))
    sig = signals.signal("BTCUSDT", clock.now())
    assert sig.direction == "hold" and sig.stale and sig.reason == "closed_bars_not_current"
