from datetime import timedelta
from decimal import Decimal

import pytest

from alodbe.markets.base import OrderRequest
from alodbe.paper.ledger import LedgerError, apply_fill
from alodbe.risk.models import RiskLimits

D = Decimal


@pytest.mark.parametrize(
    ("qty", "avg", "trade", "price", "expected"),
    [
        ("0", "0", "2", "10", ("2", "10", "0")),
        ("2", "10", "2", "20", ("4", "15", "0")),
        ("4", "15", "-1", "25", ("3", "15", "10")),
        ("3", "15", "-3", "5", ("0", "0", "-30")),
        ("2", "10", "-5", "12", ("-3", "12", "4")),  # flip long -> short
        ("-3", "12", "1", "10", ("-2", "12", "2")),  # short cover in profit
    ],
)
def test_apply_fill(qty, avg, trade, price, expected):
    got = apply_fill(D(qty), D(avg), D(trade), D(price))
    assert tuple(x.normalize() for x in got) == tuple(D(e).normalize() for e in expected)


def _order(symbol="AAPL", side="buy", qty="1", price="100"):
    return OrderRequest(symbol, side, D(qty), D(price), "test-fixture")


def test_round_trip_with_fees(services):
    eng = services.markets.get("nasdaq")
    acc = services.ledger.create_account(eng, "t", D("1000"), D("10"))  # 10 bps
    r1 = services.ledger._record_order(acc["id"], eng, _order(qty="5", price="100"))
    assert r1.status == "filled"
    a = services.ledger.get_account(acc["id"])
    assert D(a["cash"]) == D("1000") - D("500") - D("0.5")
    r2 = services.ledger._record_order(acc["id"], eng, _order(side="sell", qty="5", price="110"))
    assert r2.status == "filled"
    a = services.ledger.get_account(acc["id"])
    assert D(a["cash"]) == D("1000") - D("500.5") + D("550") - D("0.55")
    pos = services.ledger.positions(acc["id"])[0]
    assert D(pos["quantity"]) == 0 and D(pos["realized_pnl"]) == D("50")
    assert D(a["equity"]) == D(a["cash"])


def test_rejection_is_recorded_without_fill(services):
    eng = services.markets.get("nasdaq")
    acc = services.ledger.create_account(eng, "t", D("1000"), D("0"))
    r = services.ledger._record_order(acc["id"], eng, _order(qty="50"))
    assert r.status == "rejected" and r.fill_id is None
    orders = services.ledger.orders(acc["id"])
    assert orders[0]["status"] == "rejected"
    assert "max_order_notional_exceeded" in orders[0]["reject_reason"]
    assert services.ledger.get_account(acc["id"])["cash"] == "1000"
    assert services.ledger.positions(acc["id"]) == []


def test_insufficient_cash_on_spot_market(services):
    eng = services.markets.get("nasdaq")
    services.risk.set_limits(eng, RiskLimits(max_leverage=D("1"), max_order_notional=D("1000")))
    acc = services.ledger.create_account(eng, "t", D("100"), D("100"))  # 1% fee
    r = services.ledger._record_order(acc["id"], eng, _order(qty="1", price="100"))
    assert r.status == "rejected"
    assert r.decision.reasons == ("insufficient_cash",)


def test_futures_short_with_leverage(services):
    eng = services.markets.get("binance_futures")
    services.risk.set_limits(
        eng,
        RiskLimits(
            max_leverage=D("5"),
            allow_short=True,
            max_order_notional=D("5000"),
            max_position_notional=D("5000"),
        ),
    )
    acc = services.ledger.create_account(eng, "f", D("1000"), D("0"))
    r = services.ledger._record_order(
        acc["id"], eng, _order("BTCUSDT", side="sell", qty="0.04", price="100000")
    )
    assert r.status == "filled", r.decision.reasons
    a = services.ledger.get_account(acc["id"])
    assert D(a["equity"]) == D("1000")
    assert D(a["gross_exposure"]) == D("4000")
    r = services.ledger._record_order(
        acc["id"], eng, _order("BTCUSDT", side="sell", qty="0.02", price="100000")
    )
    assert "max_leverage_exceeded" in r.decision.reasons


def test_daily_loss_resets_next_local_day(services, clock):
    eng = services.markets.get("binance_futures")
    services.risk.set_limits(eng, RiskLimits(max_daily_loss=D("10"), max_order_notional=D("1000")))
    acc = services.ledger.create_account(eng, "f", D("1000"), D("0"))
    services.ledger._record_order(acc["id"], eng, _order("ETHUSDT", qty="0.1", price="1000"))
    services.ledger._record_order(acc["id"], eng, _order("ETHUSDT", "sell", qty="0.1", price="800"))
    r = services.ledger._record_order(acc["id"], eng, _order("ETHUSDT", qty="0.1", price="800"))
    assert "max_daily_loss_reached" in r.decision.reasons
    clock.set(clock.now() + timedelta(days=1))
    r = services.ledger._record_order(acc["id"], eng, _order("ETHUSDT", qty="0.1", price="800"))
    assert r.status == "filled"


def test_account_market_mismatch_and_validation(services):
    nasdaq = services.markets.get("nasdaq")
    nyse = services.markets.get("nyse")
    acc = services.ledger.create_account(nasdaq, "t", D("1000"), D("0"))
    with pytest.raises(LedgerError):
        services.ledger._record_order(acc["id"], nyse, _order())
    with pytest.raises(LedgerError):
        services.ledger.create_account(nasdaq, "t", D("0"), D("0"))
    assert acc["currency"] == "USD"


def test_order_reads_risk_state_inside_same_write_transaction(services, monkeypatch):
    engine = services.markets.get("nasdaq")
    account = services.ledger.create_account(engine, "atomic", D("1000"), D("0"))
    services.risk.set_kill_switch(True)
    get_limits = services.risk.get_limits
    get_kill_switch = services.risk.kill_switch_active
    connections = []

    def checked_limits(market_id, conn=None):
        assert conn is not None and conn.in_transaction
        connections.append(conn)
        return get_limits(market_id, conn=conn)

    def checked_kill_switch(conn=None):
        assert conn is not None and conn.in_transaction
        assert connections and connections[0] is conn
        return get_kill_switch(conn=conn)

    monkeypatch.setattr(services.risk, "get_limits", checked_limits)
    monkeypatch.setattr(services.risk, "kill_switch_active", checked_kill_switch)
    result = services.ledger._record_order(account["id"], engine, _order())
    assert result.status == "rejected"
    assert "kill_switch_active" in result.decision.reasons
    assert services.ledger.positions(account["id"]) == []
