"""Isolated tests of the delayed source, worker, risk, ledger and Academy."""

import json
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

import pytest

from alodbe.auto import academy
from alodbe.auto.worker import ActivationBlocked
from alodbe.core.clock import FixedClock
from alodbe.data.base import DataSourceError
from alodbe.data.delayed_equity import BAR, MODE
from alodbe.markets.base import OrderRequest
from alodbe.services import build_services
from tests.test_auto_paper_e2e import EQUITY_SYMBOL, SESSION_NOW, FixtureQuotes, _write_bars

D = Decimal
SOURCE = "fixture:observed-candles"
PERMISSION = "test-only"


def bar(symbol, opened, price="130"):
    closed = opened + BAR
    return {
        "symbol": symbol,
        "opened_at": opened.isoformat(),
        "closed_at": closed.isoformat(),
        "observed_at": (closed - timedelta(seconds=1)).isoformat(),
        "available_at": (closed + timedelta(minutes=1)).isoformat(),
        "received_at": (closed + timedelta(minutes=1)).isoformat(),
        "close_price": price,
        "volume": "100000",
        "corporate_action_clear": True,
    }


def publish(settings, market, *bars):
    folder = settings.data_dir / "feeds" / market
    folder.mkdir(exist_ok=True, parents=True)
    (folder / "delayed_equity.json").write_text(
        json.dumps(
            {
                "schema": "alodbe.delayed_equity.v1",
                "market_id": market,
                "timeframe": "5m",
                "price_basis": "raw",
                "source_id": SOURCE,
                "permission_ref": PERMISSION,
                "observations": bars,
            }
        )
    )


def configured(settings, market):
    return replace(
        settings,
        auto_paper_universe=(f"{market}={EQUITY_SYMBOL[market]}",),
        delayed_equity_feeds=(f"{market}={SOURCE},{PERMISSION}",),
    )


def activate(services, market):
    engine = services.markets.get(market)
    account_id = services.ledger.create_account(engine, "fixture", D("100000"), D("10"))["id"]
    worker = services.auto.get(market)
    worker.activate(account_id, worker.activation_phrase(account_id), "fixture")
    return account_id


def count(services, table):
    with services.db.connection() as conn:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


@pytest.mark.parametrize("market", SESSION_NOW.keys())
def test_delayed_e2e_restart_stop_exit_and_mode_isolation(settings, market):
    settings = configured(settings, market)
    start = SESSION_NOW[market] + timedelta(minutes=1)
    clock = FixedClock(start)
    symbol = EQUITY_SYMBOL[market]
    _write_bars(settings, market, symbol, date(2026, 12, 14))
    publish(settings, market, bar(symbol, start - timedelta(minutes=6)))
    services = build_services(settings, clock=clock)
    try:
        account_id = activate(services, market)
        worker = services.auto.get(market)
        assert worker.status()["execution_mode"] == MODE
        assert worker.run_cycle()["reason"].endswith("delayed_intent_waiting_for_next_bar")
        assert count(services, "paper_fills") == 0
        assert count(services, "delayed_equity_intents") == 1
    finally:
        services.close()

    target = start + timedelta(minutes=4)
    clock.set(target + timedelta(minutes=6))
    publish(settings, market, bar(symbol, target))
    services = build_services(settings, clock=clock)
    try:
        worker = services.auto.get(market)
        assert worker.run_cycle()["state"] == "AUTO_PAPER_RUNNING"
        assert worker.run_cycle()["state"] == "AUTO_PAPER_RUNNING"
        assert count(services, "paper_fills") == 1
        assert count(services, "delayed_equity_intents") == 0
        engine = services.markets.get(market)
        qty = D(services.ledger.positions(account_id)[0]["quantity"])
        quotes = FixtureQuotes(market, clock)
        quotes.set(symbol, "120", "121")
        quote = quotes.quote(symbol, "sell")
        assert services.ledger.mark_position(engine, quote) == 0
        order = OrderRequest(symbol, "sell", qty, quote.price, quote.source_id)
        with pytest.raises(DataSourceError, match="delayed_position_requires_delayed_execution"):
            services.ledger.place_order(account_id, engine, order, quote=quote)

        stop_bar = target + BAR
        clock.set(stop_bar + timedelta(minutes=6))
        publish(settings, market, bar(symbol, stop_bar, "120"))
        assert worker.run_cycle()["reason"].endswith("delayed_intent_waiting_for_next_bar")
        assert count(services, "paper_fills") == 1
        exit_bar = stop_bar + 2 * BAR
        clock.set(exit_bar + timedelta(minutes=6))
        publish(settings, market, bar(symbol, exit_bar, "118"))
        assert worker.run_cycle()["state"] == "AUTO_PAPER_RUNNING"
        assert count(services, "paper_fills") == 2
        assert count(services, "delayed_equity_executions") == 2
        assert count(services, "delayed_equity_intents") == 0

        with services.db.connection() as conn:
            fills = conn.execute(
                "SELECT f.price,e.observed_at,e.signal_at,e.simulated_at FROM paper_fills f "
                "JOIN delayed_equity_executions e ON e.order_id=f.order_id ORDER BY f.id"
            ).fetchall()
            feedback = conn.execute("SELECT * FROM academy_feedback").fetchone()
        assert [D(fill["price"]) for fill in fills] == [D("130.130"), D("117.882")]
        assert all(fill["signal_at"] < fill["observed_at"] < fill["simulated_at"] for fill in fills)
        assert feedback["execution_mode"] == MODE and feedback["exit_reason"] == "STOP_LOSS"
        assert feedback["fixture"] == 1
        assert academy.metrics(services.db, market, True)["feedback_count"] == 0
        assert academy.metrics(services.db, market, True, MODE)["feedback_count"] == 1
        assert worker.status()["real_orders_allowed"] is False
    finally:
        services.close()


def test_delayed_worker_rejects_missing_target_stale_data_and_kill_switch(settings):
    market = "nasdaq"
    settings = configured(settings, market)
    symbol = EQUITY_SYMBOL[market]
    start = SESSION_NOW[market] + timedelta(minutes=1)
    clock = FixedClock(start)
    _write_bars(settings, market, symbol, date(2026, 12, 14))
    services = build_services(settings, clock=clock)
    try:
        worker = services.auto.get(market)
        assert worker.automation.preflight() == "delayed_feed_missing"
        publish(settings, market, bar(symbol, start - timedelta(minutes=6)))
        account_id = activate(services, market)
        assert account_id
        assert worker.run_cycle()["state"] == "HOLD"
        clock.set(start + timedelta(minutes=6))
        assert worker.run_cycle()["reason"].endswith("delayed_observation_stale")
        assert count(services, "paper_fills") == 0
        after_target = start + timedelta(minutes=9)
        publish(settings, market, bar(symbol, after_target))
        clock.set(after_target + timedelta(minutes=6))
        assert worker.run_cycle()["reason"].endswith("delayed_target_bar_missing")
        assert count(services, "delayed_equity_intents") == 0
        services.risk.set_kill_switch(True)
        assert worker.run_cycle()["state"] == "RISK_STOP"
        assert count(services, "paper_fills") == 0
    finally:
        services.close()


def test_delayed_activation_rejects_duplicate_feed_and_requires_mode_confirmation(settings):
    market = "nasdaq"
    settings = configured(settings, market)
    symbol = EQUITY_SYMBOL[market]
    clock = FixedClock(SESSION_NOW[market])
    item = bar(symbol, clock.now() - 2 * BAR)
    publish(settings, market, item, item)
    services = build_services(settings, clock=clock)
    try:
        worker = services.auto.get(market)
        engine = services.markets.get(market)
        account_id = services.ledger.create_account(engine, "fixture", D("10000"), D("10"))["id"]
        with pytest.raises(PermissionError):
            worker.activate(account_id, f"AUTO PAPER {market} {account_id}", "fixture")
        with pytest.raises(ActivationBlocked, match="delayed_feed_duplicate_bar"):
            worker.activate(account_id, worker.activation_phrase(account_id), "fixture")
        assert count(services, "paper_fills") == 0
    finally:
        services.close()
