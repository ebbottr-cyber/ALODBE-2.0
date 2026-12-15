from decimal import Decimal

import pytest

from alodbe.markets.base import OrderRequest
from alodbe.risk.models import AccountSnapshot, PositionView, RiskLimits
from tests.conftest import ALL_OPEN


def snap(cash="10000", positions=(), realized_today="0", known_day_start=True):
    base = AccountSnapshot(1, Decimal(cash), tuple(positions), Decimal(realized_today))
    if not known_day_start:
        return base
    # Day start = today's equity before today's (realized) loss.
    return AccountSnapshot(
        1,
        Decimal(cash),
        tuple(positions),
        Decimal(realized_today),
        day_start_equity=base.equity - Decimal(realized_today),
    )


def test_unknown_day_start_blocks_new_risk_but_not_exits(services, nasdaq):
    held = [PositionView("AAPL", Decimal("5"), Decimal("100"))]
    s = snap(positions=held, known_day_start=False)
    assert check(services, nasdaq, order(), s).reasons == ("day_start_equity_unknown",)
    assert check(services, nasdaq, order(side="sell"), s).approved


def order(symbol="AAPL", side="buy", qty="1", price="100"):
    return OrderRequest(symbol, side, Decimal(qty), Decimal(price), "test")


@pytest.fixture
def nasdaq(services):
    return services.markets.get("nasdaq")


def check(services, engine, o, s, **limit_kw):
    limits = RiskLimits(**limit_kw) if limit_kw else None
    return services.risk.check(engine, o, s, at=ALL_OPEN, limits=limits)


def test_approves_within_limits(services, nasdaq):
    assert check(services, nasdaq, order(), snap()).approved


def test_kill_switch_blocks_everything(services, nasdaq):
    services.risk.set_kill_switch(True)
    d = check(services, nasdaq, order(), snap())
    assert not d.approved and "kill_switch_active" in d.reasons
    services.risk.set_kill_switch(False)
    assert check(services, nasdaq, order(), snap()).approved


def test_order_notional_limit(services, nasdaq):
    d = check(services, nasdaq, order(qty="11"), snap())
    assert "max_order_notional_exceeded" in d.reasons


def test_short_blocked_unless_allowed(services, nasdaq):
    d = check(services, nasdaq, order(side="sell"), snap())
    assert "short_selling_not_allowed" in d.reasons
    d = check(services, nasdaq, order(side="sell"), snap(), allow_short=True)
    assert d.approved


def test_closed_session(services, nasdaq):
    from datetime import UTC, datetime

    d = services.risk.check(nasdaq, order(), snap(), at=datetime(2026, 12, 13, tzinfo=UTC))
    assert "market_session_closed" in d.reasons


def test_leverage_and_position_limits(services, nasdaq):
    d = check(services, nasdaq, order(qty="9"), snap(cash="500"))
    assert "max_leverage_exceeded" in d.reasons
    existing = [PositionView("AAPL", Decimal("45"), Decimal("100"))]
    d = check(services, nasdaq, order(qty="6"), snap(positions=existing))
    assert "max_position_notional_exceeded" in d.reasons
    # reducing an oversized position is always allowed
    assert check(services, nasdaq, order(side="sell", qty="5"), snap(positions=existing)).approved


def test_max_open_positions(services, nasdaq):
    held = [PositionView(f"S{i}", Decimal("1"), Decimal("10")) for i in range(5)]
    d = check(services, nasdaq, order(), snap(positions=held))
    assert "max_open_positions_reached" in d.reasons


def test_daily_loss_blocks_new_risk_but_not_reduction(services, nasdaq):
    held = [PositionView("AAPL", Decimal("5"), Decimal("100"))]
    s = snap(positions=held, realized_today="-250")
    assert "max_daily_loss_reached" in check(services, nasdaq, order(), s).reasons
    assert check(services, nasdaq, order(side="sell"), s).approved


def test_limits_validated_against_market_spec(services, nasdaq):
    bist = services.markets.get("bist")
    with pytest.raises(ValueError):
        services.risk.set_limits(bist, RiskLimits(allow_short=True))
    with pytest.raises(ValueError):
        services.risk.set_limits(nasdaq, RiskLimits(max_leverage=Decimal("2")))
    bf = services.markets.get("binance_futures")
    saved = services.risk.set_limits(bf, RiskLimits(max_leverage=Decimal("5"), allow_short=True))
    assert services.risk.get_limits("binance_futures") == saved


@pytest.mark.parametrize(
    ("position_qty", "side", "trade_qty"),
    [("5", "sell", "6"), ("5", "sell", "10"), ("-5", "buy", "6")],
)
def test_flip_is_new_exposure_after_daily_loss(services, nasdaq, position_qty, side, trade_qty):
    held = [PositionView("AAPL", Decimal(position_qty), Decimal("100"))]
    d = check(
        services,
        nasdaq,
        order(side=side, qty=trade_qty),
        snap(positions=held, realized_today="-250"),
        allow_short=True,
    )
    assert not d.approved
    assert "max_daily_loss_reached" in d.reasons


def test_bealod_allows_fifth_but_rejects_sixth_position(services):
    engine = services.markets.get("bealod_solana")
    held = [PositionView(f"S{i}", Decimal("1"), Decimal("10")) for i in range(5)]
    assert services.risk.get_limits(engine.id).max_open_positions == 5
    assert check(services, engine, order(), snap(positions=held[:4])).approved
    decision = check(services, engine, order(), snap(positions=held), max_open_positions=10)
    assert "max_open_positions_reached" in decision.reasons
    assert check(services, engine, order(symbol="S0", side="sell"), snap(positions=held)).approved
    with pytest.raises(ValueError, match="BEALOD maximum open positions is five"):
        services.risk.set_limits(engine, RiskLimits(max_open_positions=6))
    services.risk.set_limits(engine, RiskLimits(max_open_positions=3))
    assert services.risk.get_limits(engine.id).max_open_positions == 3
