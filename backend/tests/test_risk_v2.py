"""Central risk: reduce-only exits, marked equity, drawdown, market-wide limits."""

import threading
from datetime import timedelta
from decimal import Decimal

from alodbe.data.quotes import ExecutionQuote
from alodbe.markets.base import OrderRequest
from alodbe.risk.models import RiskLimits

D = Decimal
MINTS = [
    "So11111111111111111111111111111111111111112",
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",
    "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263",
    "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN",
    "7GCihgDB8fe6KNjn2MYtkzZcRjQy3t9GHdC8uHYmW2hr",
]


def _order(symbol="AAPL", side="buy", qty="1", price="100"):
    return OrderRequest(symbol, side, D(qty), D(price), "test-fixture")


def _limits(**kw):
    base = {
        "max_order_notional": D("1000"),
        "max_position_notional": D("5000"),
        "max_market_exposure": D("100000"),
    }
    return RiskLimits(**{**base, **kw})


def test_kill_switch_and_market_stop_still_allow_closing(services):
    eng = services.markets.get("nasdaq")
    acc = services.ledger.create_account(eng, "t", D("10000"), D("0"))
    assert services.ledger._record_order(acc["id"], eng, _order(qty="5")).status == "filled"
    services.risk.set_kill_switch(True)
    opened = services.ledger._record_order(acc["id"], eng, _order(qty="1"))
    assert opened.status == "rejected" and "kill_switch_active" in opened.decision.reasons
    assert services.ledger._record_order(acc["id"], eng, _order("AAPL", "sell", "2")).status == (
        "filled"
    )
    services.risk.set_kill_switch(False)
    services.risk.set_limits(eng, _limits(trading_enabled=False))
    stopped = services.ledger._record_order(acc["id"], eng, _order(qty="1"))
    assert "market_trading_disabled" in stopped.decision.reasons
    closed = services.ledger._record_order(acc["id"], eng, _order("AAPL", "sell", "3"))
    assert closed.status == "filled", closed.decision.reasons


def test_order_notional_cap_does_not_trap_a_position(services):
    eng = services.markets.get("nasdaq")
    acc = services.ledger.create_account(eng, "t", D("10000"), D("0"))
    for _ in range(3):
        assert services.ledger._record_order(acc["id"], eng, _order(qty="10")).status == "filled"
    services.risk.set_limits(eng, _limits(max_order_notional=D("500")))
    # Closing 3000 of exposure in one order exceeds the entry cap but must be allowed.
    closed = services.ledger._record_order(acc["id"], eng, _order("AAPL", "sell", "30"))
    assert closed.status == "filled", closed.decision.reasons
    entry = services.ledger._record_order(acc["id"], eng, _order(qty="10"))
    assert "max_order_notional_exceeded" in entry.decision.reasons


def test_covering_a_short_is_allowed_after_shorting_is_disabled(services):
    eng = services.markets.get("binance_futures")
    services.risk.set_limits(eng, _limits(max_leverage=D("5"), allow_short=True))
    acc = services.ledger.create_account(eng, "f", D("1000"), D("0"))
    short = _order("ETHUSDT", "sell", "0.5", "1000")
    assert services.ledger._record_order(acc["id"], eng, short).status == "filled"
    services.risk.set_limits(eng, _limits(max_leverage=D("5"), allow_short=False))
    cover = services.ledger._record_order(acc["id"], eng, _order("ETHUSDT", "buy", "0.2", "1000"))
    assert cover.status == "filled", cover.decision.reasons


def _mark(services, eng, symbol, price, side="sell"):
    quote = ExecutionQuote(
        eng.id, symbol, side, D(price), D("1000000"), services.clock.now(), "test-mark-source"
    )
    return services.ledger.mark_position(eng, quote)


def test_unrealized_loss_counts_toward_daily_loss(services):
    eng = services.markets.get("binance_futures")
    services.risk.set_limits(eng, _limits(max_daily_loss=D("50")))
    acc = services.ledger.create_account(eng, "f", D("1000"), D("0"))
    assert services.ledger._record_order(acc["id"], eng, _order("ETHUSDT", qty="0.5", price="1000"))
    # Nothing realized; a validated quote marks the position 120 lower (-60 unrealized).
    assert _mark(services, eng, "ETHUSDT", "880") == 1
    account = services.ledger.get_account(acc["id"])
    assert D(account["realized_today"]) == 0
    assert D(account["daily_pnl"]) == D("-60")
    pos = services.ledger.positions(acc["id"])[0]
    assert pos["mark_source"] == "test-mark-source"
    blocked = services.ledger._record_order(
        acc["id"], eng, _order("BTCUSDT", qty="0.001", price="880")
    )
    assert "max_daily_loss_reached" in blocked.decision.reasons
    exit_ = services.ledger._record_order(acc["id"], eng, _order("ETHUSDT", "sell", "0.5", "880"))
    assert exit_.status == "filled"


def test_marks_must_be_fresh_and_server_identified(services):
    eng = services.markets.get("binance_futures")
    acc = services.ledger.create_account(eng, "f", D("1000"), D("0"))
    services.ledger._record_order(acc["id"], eng, _order("ETHUSDT", qty="0.1", price="1000"))
    stale = ExecutionQuote(
        eng.id,
        "ETHUSDT",
        "sell",
        D("1"),
        D("1"),
        services.clock.now() - timedelta(minutes=5),
        "src",
    )
    import pytest

    from alodbe.data.base import DataSourceError

    with pytest.raises(DataSourceError, match="quote_stale_or_future"):
        services.ledger.mark_position(eng, stale)
    assert services.ledger.positions(acc["id"])[0]["last_price"] == "1000"


def test_drawdown_from_recorded_peak_blocks_new_risk(services):
    eng = services.markets.get("binance_futures")
    services.risk.set_limits(eng, _limits(max_drawdown_pct=D("10"), max_daily_loss=D("100000")))
    acc = services.ledger.create_account(eng, "f", D("1000"), D("0"))
    services.ledger._record_order(acc["id"], eng, _order("ETHUSDT", qty="0.5", price="1000"))
    _mark(services, eng, "ETHUSDT", "1400")  # equity 1200: new peak
    assert D(services.ledger.get_account(acc["id"])["peak_equity"]) == D("1200")
    _mark(services, eng, "ETHUSDT", "1150")  # equity 1075: 10.4% below peak
    account = services.ledger.get_account(acc["id"])
    assert D(account["drawdown_pct"]) >= D("10")
    r = services.ledger._record_order(acc["id"], eng, _order("BTCUSDT", qty="0.001", price="1000"))
    assert "max_drawdown_reached" in r.decision.reasons


def test_market_exposure_counts_every_account(services):
    eng = services.markets.get("nasdaq")
    services.risk.set_limits(
        eng, _limits(max_market_exposure=D("1500"), max_position_notional=D("1500"))
    )
    a = services.ledger.create_account(eng, "a", D("10000"), D("0"))
    b = services.ledger.create_account(eng, "b", D("10000"), D("0"))
    assert services.ledger._record_order(a["id"], eng, _order("AAPL", qty="10")).status == "filled"
    r = services.ledger._record_order(b["id"], eng, _order("MSFT", qty="6"))
    assert "max_market_exposure_exceeded" in r.decision.reasons
    assert services.ledger._record_order(b["id"], eng, _order("MSFT", qty="5")).status == "filled"


def test_stale_marks_on_other_positions_block_new_risk(services, clock):
    eng = services.markets.get("binance_futures")
    services.risk.set_limits(eng, _limits(max_mark_age_hours=24))
    acc = services.ledger.create_account(eng, "f", D("1000"), D("0"))
    services.ledger._record_order(acc["id"], eng, _order("ETHUSDT", qty="0.1", price="1000"))
    clock.set(clock.now() + timedelta(hours=25))
    r = services.ledger._record_order(acc["id"], eng, _order("BTCUSDT", qty="0.001", price="1000"))
    assert "stale_position_marks" in r.decision.reasons
    # Adding to the same symbol re-marks it at the fresh order price: allowed.
    same = services.ledger._record_order(acc["id"], eng, _order("ETHUSDT", qty="0.1", price="1000"))
    assert same.status == "filled", same.decision.reasons


def test_bealod_five_positions_is_global_and_atomic_under_concurrency(services):
    eng = services.markets.get("bealod_solana")
    services.risk.set_limits(eng, _limits(max_open_positions=5, enforce_session=False))
    accounts = [services.ledger.create_account(eng, f"b{i}", D("1000"), D("30")) for i in range(2)]
    start = threading.Barrier(6)
    results = []

    def attempt(account_id, mint):
        start.wait()
        results.append(services.ledger._record_order(account_id, eng, _order(mint, price="1")))

    threads = [
        threading.Thread(target=attempt, args=(accounts[i % 2]["id"], mint))
        for i, mint in enumerate(MINTS)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    filled = [r for r in results if r.status == "filled"]
    rejected = [r for r in results if r.status == "rejected"]
    assert len(results) == 6
    assert len(filled) == 5
    assert rejected[0].decision.reasons == ("bealod_global_max_open_positions_reached",)
    with services.db.connection() as conn:
        open_rows = conn.execute(
            "SELECT quantity FROM paper_positions p JOIN paper_accounts a ON a.id=p.account_id "
            "WHERE a.market_id='bealod_solana'"
        ).fetchall()
    assert sum(1 for r in open_rows if D(r[0]) != 0) == 5
