"""Per-market automatic Paper E2E: real worker, real ledger, real central risk.

Every price here comes from a deterministic *fixture* provider whose source id starts
with ``fixture:``; the resulting Academy rows are flagged ``fixture=1`` and excluded
from reported metrics. None of this is a real trade or a real market price.

Steps per market: account -> worker start -> validated fixture prices -> entry signal
-> central risk -> auto paper order -> position -> fresh mark -> SL/TP -> auto close ->
fee and P/L check -> Academy feedback -> restart -> no duplicate.
"""

from __future__ import annotations

import json
import time as _time
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from itertools import count

import pytest

from alodbe.auto import academy
from alodbe.core.clock import FixedClock
from alodbe.data.base import DataSourceError
from alodbe.data.quotes import ExecutionQuote
from alodbe.markets.bealod_intents import SizedPoolQuote
from alodbe.markets.bealod_shadow import _utc
from alodbe.markets.calendars import CALENDARS
from alodbe.markets.etre_bridge import STRATEGY, UPSTREAM_COMMIT
from alodbe.risk.models import RiskLimits
from alodbe.services import build_services

D = Decimal
MINT = "7GCihgDB8fe6KNjn2MYtkzZcRjQy3t9GHdC8uHYmW2hr"
PAIR = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"

#: In-session instants (UTC) for each equity market on Tuesday 2026-12-15.
SESSION_NOW = {
    "nasdaq": datetime(2026, 12, 15, 15, 0, tzinfo=UTC),
    "nyse": datetime(2026, 12, 15, 15, 0, tzinfo=UTC),
    "bist": datetime(2026, 12, 15, 9, 0, tzinfo=UTC),
    "xetra": datetime(2026, 12, 15, 9, 0, tzinfo=UTC),
}
EQUITY_SYMBOL = {"nasdaq": "AAPL", "nyse": "IBM", "bist": "THYAO", "xetra": "SAP"}


class FixtureQuotes:
    """Deterministic top-of-book; observation time = the injected clock."""

    source_id = "fixture:quotes"

    def __init__(self, market_id: str, clock: FixedClock) -> None:
        self.market_id = market_id
        self.clock = clock
        self.book: dict[str, tuple[D, D, D]] = {}
        self.lag = timedelta(0)
        self.fail: str | None = None

    def set(self, symbol: str, bid: str, ask: str, size: str = "1000000") -> None:
        self.book[symbol] = (D(bid), D(ask), D(size))

    def quote(self, symbol: str, side: str) -> ExecutionQuote:
        if self.fail:
            raise DataSourceError(self.fail)
        if symbol not in self.book:
            raise DataSourceError("fixture_quote_missing")
        bid, ask, size = self.book[symbol]
        return ExecutionQuote(
            self.market_id,
            symbol,
            side,
            ask if side == "buy" else bid,
            size,
            self.clock.now() - self.lag,
            self.source_id,
        )


def _write_bars(settings, market_id: str, symbol: str, last: date, n: int = 70) -> None:
    """Rising closed daily bars (SMA20 > SMA50) on trading days up to ``last``."""
    calendar = CALENDARS[market_id]
    days: list[date] = []
    day = last
    while len(days) < n:
        if day.weekday() < 5 and day not in calendar.holidays:
            days.append(day)
        day -= timedelta(days=1)
    root = settings.data_dir / "csv" / market_id
    root.mkdir(parents=True, exist_ok=True)
    lines = ["open_time,open,high,low,close,volume"]
    for i, d in enumerate(reversed(days)):
        close = D(100) + D(i) / 2
        lines.append(f"{d.isoformat()}T00:00:00Z,{close},{close + 1},{close - 1},{close},1000")
    (root / f"{symbol}_1d.csv").write_text("\n".join(lines) + "\n")


def _activate(services, market_id: str, initial: str, fee_bps: str) -> int:
    engine = services.markets.get(market_id)
    account = services.ledger.create_account(engine, f"auto-{market_id}", D(initial), D(fee_bps))
    worker = services.auto.get(market_id)
    status = worker.activate(account["id"], f"AUTO PAPER {market_id} {account['id']}", "e2e")
    assert status["state"] == "READY" and status["enabled"]
    return account["id"]


def _start_and_wait(worker, cycles: int = 1) -> None:
    worker.interval = 0.05
    assert worker.start() is True
    deadline = _time.monotonic() + 20
    while worker.status()["cycles"] < cycles and _time.monotonic() < deadline:
        _time.sleep(0.02)
    worker.stop()
    assert worker.status()["cycles"] >= cycles


def _orders(services, account_id: int) -> list[dict]:
    with services.db.connection() as conn:
        return [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM paper_orders WHERE account_id=? ORDER BY id", (account_id,)
            )
        ]


def _trade(services, account_id: int) -> dict:
    with services.db.connection() as conn:
        return dict(
            conn.execute(
                "SELECT * FROM auto_paper_trades WHERE account_id=? ORDER BY id DESC LIMIT 1",
                (account_id,),
            ).fetchone()
        )


def _assert_academy_fixture_only(services, market_id: str) -> dict:
    real = academy.metrics(services.db, market_id)
    assert real["feedback_count"] == 0  # fixtures are never reported as real trades
    shown = academy.metrics(services.db, market_id, include_fixture=True)
    assert shown["feedback_count"] == 1
    with services.db.connection() as conn:
        row = conn.execute(
            "SELECT * FROM academy_feedback WHERE market_id=?", (market_id,)
        ).fetchone()
    assert row["fixture"] == 1
    return dict(row)


# --- equities ---------------------------------------------------------------------
@pytest.mark.parametrize("market_id", ["bist", "nasdaq", "nyse", "xetra"])
def test_equity_market_full_auto_paper_cycle(settings, market_id):
    clock = FixedClock(SESSION_NOW[market_id])
    symbol = EQUITY_SYMBOL[market_id]
    _write_bars(settings, market_id, symbol, date(2026, 12, 14))
    settings = replace(
        settings, auto_paper_universe=(f"{market_id}={symbol}",), quote_feed_markets=()
    )
    services = build_services(settings, clock=clock)
    try:
        worker = services.auto.get(market_id)
        # 1-2: without a source the market is honestly BLOCKED.
        assert worker.automation.blockers() == ["execution_quote_source_not_configured"]
        quotes = FixtureQuotes(market_id, clock)
        worker.automation.provider = quotes
        account_id = _activate(services, market_id, "100000", "10")
        quotes.set(symbol, "130.00", "130.10")
        _start_and_wait(worker)  # 2/4/5/6: scheduler thread: signal -> risk -> paper order
        positions = services.ledger.positions(account_id)
        assert len(positions) == 1 and D(positions[0]["quantity"]) > 0
        trade = _trade(services, account_id)
        assert trade["status"] == "open" and trade["direction"] == "long"
        assert trade["strategy_id"] == "EQUITY_SMA20_50_BASELINE_V1"
        assert D(trade["entry_price"]) == D("130.10")
        qty = D(trade["quantity"])
        entry_order = _orders(services, account_id)[0]
        assert entry_order["client_key"].startswith(f"entry:{market_id}:{symbol}:long:")
        assert worker.status()["state"] == "AUTO_PAPER_RUNNING"

        # 8: fresh side-correct mark (long marked at the bid).
        clock.set(clock.now() + timedelta(seconds=30))
        quotes.set(symbol, "131.00", "131.10")
        assert worker.run_cycle()["state"] == "AUTO_PAPER_RUNNING"
        pos = services.ledger.positions(account_id)[0]
        assert pos["last_price"] == "131.00" and pos["mark_source"] == "fixture:quotes"

        # 9-10: take profit (+12%) closes automatically.
        clock.set(clock.now() + timedelta(seconds=30))
        quotes.set(symbol, "146.00", "146.10")
        worker.run_cycle()
        assert D(services.ledger.positions(account_id)[0]["quantity"]) == 0
        trade = _trade(services, account_id)
        assert trade["status"] == "closed" and trade["exit_reason"] == "TAKE_PROFIT"

        # 11: fee and P/L reconcile with the ledger.
        fee_rate = D(10) / D(10000)
        entry_fee = qty * D("130.10") * fee_rate
        exit_fee = qty * D("146.00") * fee_rate
        gross = qty * (D("146.00") - D("130.10"))
        assert D(trade["gross_pnl"]) == gross
        assert D(trade["net_pnl"]) == gross - entry_fee - exit_fee
        account = services.ledger.get_account(account_id)
        assert D(account["cash"]) == D(100000) + gross - entry_fee - exit_fee

        # 12: Academy feedback written atomically with the exit fill.
        row = _assert_academy_fixture_only(services, market_id)
        assert row["exit_reason"] == "TAKE_PROFIT" and row["signal_correct"] == 1
        orders_before = len(_orders(services, account_id))
    finally:
        services.close()

    # 13-14: restart -> activation persisted, same signal is not executed twice.
    services = build_services(settings, clock=clock)
    try:
        worker = services.auto.get(market_id)
        assert worker.status()["enabled"] and worker.status()["account_id"] == account_id
        quotes = FixtureQuotes(market_id, clock)
        quotes.set(symbol, "146.00", "146.10")
        worker.automation.provider = quotes
        report = worker.run_cycle()
        assert report["state"] == "HOLD", report
        assert len(_orders(services, account_id)) == orders_before
        assert any(e["detail"].get("reason") == "signal_already_executed" for e in worker.events(5))
    finally:
        services.close()


# --- Binance (ETRE signal contract) -----------------------------------------------
def _etre_file(path, clock, direction="short", symbol="BTCUSDT", signal_at=None):
    payload = {
        "schema": "alodbe.etre_signal.v1",
        "strategy": STRATEGY,
        "upstream_commit": UPSTREAM_COMMIT,
        "worker_id": "fixture-etre",
        "generated_at": clock.now().isoformat(),
        "signals": [
            {
                "symbol": symbol,
                "direction": direction,
                "signal_at": (signal_at or clock.now() - timedelta(seconds=5)).isoformat(),
                "leverage": "3",
                "stop_loss_pct": "0.02",
                "take_profit_pct": "0.04",
                "regime": "trend_down",
                "reason": "fixture_etre_short",
            }
        ],
    }
    path.write_text(json.dumps(payload))


class FixtureFunding:
    source_id = "fixture:funding"

    def __init__(self) -> None:
        self.rows: list[tuple[datetime, D, D]] = []

    def settlements(self, symbol, since):
        return [r for r in self.rows if r[0] > since]


def test_binance_full_auto_paper_cycle_with_short_leverage_and_funding(settings, tmp_path):
    clock = FixedClock(datetime(2026, 12, 15, 15, 0, tzinfo=UTC))
    signal_file = tmp_path / "etre-signals.json"
    settings = replace(settings, etre_signal_file=signal_file)
    services = build_services(settings, clock=clock)
    signal_at = clock.now() - timedelta(seconds=5)
    try:
        worker = services.auto.get("binance_futures")
        engine = services.markets.get("binance_futures")
        assert "etre_signal_contract_not_published" in worker.automation.blockers()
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
        quotes = FixtureQuotes("binance_futures", clock)
        funding = FixtureFunding()
        worker.automation.provider = quotes
        worker.automation._funding = funding
        _etre_file(signal_file, clock, signal_at=signal_at)
        account_id = _activate(services, "binance_futures", "10000", "4")
        quotes.set("BTCUSDT", "50000", "50001")
        assert worker.automation.blockers() == []
        _start_and_wait(worker)
        pos = services.ledger.positions(account_id)[0]
        qty = -D(pos["quantity"])
        assert qty == D("0.099")  # 1% equity risk / 2% stop, capped at 5000 notional
        trade = _trade(services, account_id)
        assert trade["direction"] == "short" and D(trade["stop_price"]) == D(51000)

        # Funding settlement while the short is open (short receives a positive rate).
        clock.set(clock.now() + timedelta(minutes=1))
        funding.rows.append((clock.now() - timedelta(seconds=10), D("0.0001"), D("49500")))
        _etre_file(signal_file, clock, signal_at=signal_at)
        quotes.set("BTCUSDT", "49499", "49500")
        worker.run_cycle()
        pos = services.ledger.positions(account_id)[0]
        assert pos["last_price"] == "49500"  # short marked at the ask
        with services.db.connection() as conn:
            fund = conn.execute("SELECT * FROM paper_funding").fetchall()
        assert len(fund) == 1 and D(fund[0]["amount"]) == qty * D(49500) * D("0.0001")

        # Take profit at -4% closes the short.
        clock.set(clock.now() + timedelta(minutes=1))
        _etre_file(signal_file, clock, signal_at=signal_at)
        quotes.set("BTCUSDT", "47900", "47950")
        worker.run_cycle()
        trade = _trade(services, account_id)
        assert trade["status"] == "closed" and trade["exit_reason"] == "TAKE_PROFIT"
        fee = D(4) / D(10000)
        gross = qty * (D(50000) - D(47950))
        funding_amount = qty * D(49500) * D("0.0001")
        expected = gross - qty * D(50000) * fee - qty * D(47950) * fee + funding_amount
        assert D(trade["net_pnl"]) == expected
        row = _assert_academy_fixture_only(services, "binance_futures")
        assert D(row["funding"]) == funding_amount
        n_orders = len(_orders(services, account_id))
    finally:
        services.close()

    services = build_services(settings, clock=clock)
    try:
        worker = services.auto.get("binance_futures")
        worker.automation.provider = FixtureQuotes("binance_futures", clock)
        worker.automation.provider.set("BTCUSDT", "47900", "47950")
        _etre_file(signal_file, clock, signal_at=signal_at)
        worker.run_cycle()
        assert len(_orders(services, account_id)) == n_orders  # same signal: no re-entry
    finally:
        services.close()


def test_binance_signal_with_wrong_commit_is_refused(settings, tmp_path):
    clock = FixedClock(datetime(2026, 12, 15, 15, 0, tzinfo=UTC))
    signal_file = tmp_path / "s.json"
    services = build_services(replace(settings, etre_signal_file=signal_file), clock=clock)
    try:
        _etre_file(signal_file, clock)
        data = json.loads(signal_file.read_text())
        data["upstream_commit"] = "0" * 40
        signal_file.write_text(json.dumps(data))
        worker = services.auto.get("binance_futures")
        worker.automation.provider = FixtureQuotes("binance_futures", clock)
        assert worker.automation.blockers() == ["etre_commit_not_verified"]
        clock.set(clock.now() + timedelta(minutes=5))
        _etre_file(signal_file, FixedClock(clock.now() - timedelta(minutes=10)))
        assert worker.automation.blockers() == ["etre_signal_file_stale_or_future"]
    finally:
        services.close()


# --- BEALOD -----------------------------------------------------------------------
class FixtureSized:
    source_id = "fixture:sized"

    def __init__(self, clock: FixedClock) -> None:
        self.clock = clock
        self.buy_price = D("1.00")
        self.sell_price = D("1.00")
        self._refs = count(1)

    def _q(self, watch, side, qty, price):
        return SizedPoolQuote(
            watch.mint,
            watch.pair_address,
            watch.quote_mint,
            side,
            qty,
            price,
            self.clock.now(),
            self.source_id,
            f"fixture-{next(self._refs)}",
        )

    def buy_quote(self, watch, max_notional_usd):
        qty = (max_notional_usd / self.buy_price).quantize(D("0.000001"), rounding="ROUND_DOWN")
        return self._q(watch, "buy", qty, self.buy_price)

    def sell_quote(self, watch, quantity):
        return self._q(watch, "sell", quantity, self.sell_price)


def _bealod_samples(services, now: datetime) -> None:
    start = now - timedelta(seconds=10 + 6 * 60)
    with services.db.transaction() as conn:
        for i in range(7):
            at = start + timedelta(seconds=60 * i)
            conn.execute(
                "INSERT INTO bealod_shadow_samples VALUES(?,?,?,?,?,?)",
                (MINT, PAIR, USDC, _utc(at), str(D("1.00") + D(i) / 100), "50000"),
            )
        conn.execute(
            "INSERT INTO bealod_shadow_attempts(mint,attempted_utc,status) VALUES(?,?,?)",
            (MINT, _utc(at), "OBSERVED"),
        )


def _bealod_risk_fixture(services, provider, clock):
    from tests.test_bealod_scanner import _mint_account, _pair

    scanner = services.bealod_watchlist.scanner
    pair = _pair(MINT, now=clock.now())
    pair["pairAddress"] = PAIR
    pair["quoteToken"]["address"] = USDC
    scanner.quotes = provider
    scanner._rpc = lambda *_args: _mint_account()
    scanner._get = lambda url: (
        [{"chainId": "solana", "tokenAddress": MINT}] if "token-profiles" in url else [pair]
    )
    scanner._sleep = lambda _: None
    assert scanner.scan()["by_status"] == {"eligible": 1}


def test_bealod_full_auto_paper_cycle(settings):
    clock = FixedClock(datetime(2026, 12, 15, 15, 0, tzinfo=UTC))
    settings = replace(
        settings,
        solana_observations_approved=True,
        bealod_watchlist=(f"{MINT}:{PAIR}:{USDC}",),
        bealod_dynamic_watchlist=True,
        bealod_dex_approved=True,
    )
    services = build_services(settings, clock=clock)
    try:
        worker = services.auto.get("bealod_solana")
        assert worker.automation.blockers() == ["bealod_size_quote_provider_not_configured"]
        provider = FixtureSized(clock)
        worker.automation.set_provider(provider)
        _bealod_risk_fixture(services, provider, clock)
        account_id = _activate(services, "bealod_solana", "1000", "30")
        _bealod_samples(services, clock.now())
        assert services.bealod_shadow.status()["watches"][0]["decision"]["state"] == "LONG_BIAS"
        _start_and_wait(worker)
        pos = services.ledger.positions(account_id)[0]
        qty = D(pos["quantity"])
        assert qty > 0 and D(pos["avg_price"]) == D("1.005")  # 0.5% slippage on the buy
        trade = _trade(services, account_id)
        assert trade["strategy_id"] == "BEALOD_SMA3_5_OBSERVATION_V2"

        clock.set(clock.now() + timedelta(seconds=30))
        provider.sell_price = D("1.02")
        worker.run_cycle()
        assert services.ledger.positions(account_id)[0]["last_price"] == str(
            D("1.02") * (1 - D("0.005"))
        )

        clock.set(clock.now() + timedelta(seconds=30))
        provider.sell_price = D("1.10")
        worker.run_cycle()
        trade = _trade(services, account_id)
        assert trade["status"] == "closed" and trade["exit_reason"] == "TAKE_PROFIT"
        exit_price = D("1.10") * D("0.995")
        gross = qty * (exit_price - D("1.005"))
        fees = qty * D("1.005") * D("0.003") + qty * exit_price * D("0.003")
        assert D(trade["net_pnl"]) == gross - fees
        _assert_academy_fixture_only(services, "bealod_solana")
        n_orders = len(_orders(services, account_id))
    finally:
        services.close()

    services = build_services(settings, clock=clock)
    try:
        worker = services.auto.get("bealod_solana")
        worker.automation.set_provider(FixtureSized(clock))
        report = worker.run_cycle()
        assert report["state"] in ("HOLD", "WARMUP"), report
        assert len(_orders(services, account_id)) == n_orders
    finally:
        services.close()


def test_bealod_worker_cannot_open_a_sixth_global_position(settings):
    from tests.test_risk_v2 import MINTS, _order

    clock = FixedClock(datetime(2026, 12, 15, 15, 0, tzinfo=UTC))
    settings = replace(
        settings,
        solana_observations_approved=True,
        bealod_watchlist=(f"{MINT}:{PAIR}:{USDC}",),
        bealod_dynamic_watchlist=True,
        bealod_dex_approved=True,
    )
    services = build_services(settings, clock=clock)
    try:
        engine = services.markets.get("bealod_solana")
        other = services.ledger.create_account(engine, "other", D("1000"), D("30"))
        for mint in MINTS[:5]:
            r = services.ledger._record_order(other["id"], engine, _order(mint, price="1"))
            assert r.status == "filled"
        worker = services.auto.get("bealod_solana")
        provider = FixtureSized(clock)
        worker.automation.set_provider(provider)
        _bealod_risk_fixture(services, provider, clock)
        account_id = _activate(services, "bealod_solana", "1000", "30")
        _bealod_samples(services, clock.now())
        worker.run_cycle()
        assert services.ledger.positions(account_id) == []
        events = [e["detail"]["reason"] for e in worker.events(10)]
        assert any("bealod_global_max_open_positions_reached" in r for r in events), events
    finally:
        services.close()


# --- shared safety behaviour ------------------------------------------------------
@pytest.fixture
def nasdaq_auto(settings):
    clock = FixedClock(SESSION_NOW["nasdaq"])
    _write_bars(settings, "nasdaq", "AAPL", date(2026, 12, 14))
    services = build_services(replace(settings, auto_paper_universe=("nasdaq=AAPL",)), clock=clock)
    worker = services.auto.get("nasdaq")
    quotes = FixtureQuotes("nasdaq", clock)
    quotes.set("AAPL", "130.00", "130.10")
    worker.automation.provider = quotes
    account_id = _activate(services, "nasdaq", "100000", "10")
    yield services, worker, quotes, clock, account_id
    services.close()


def test_kill_switch_blocks_entries_but_allows_safe_stop_loss_exit(nasdaq_auto):
    services, worker, quotes, clock, account_id = nasdaq_auto
    services.risk.set_kill_switch(True)
    assert worker.run_cycle()["state"] == "RISK_STOP"
    assert services.ledger.positions(account_id) == []
    services.risk.set_kill_switch(False)
    worker.run_cycle()
    assert len(services.ledger.positions(account_id)) == 1
    services.risk.set_kill_switch(True)
    clock.set(clock.now() + timedelta(seconds=30))
    quotes.set("AAPL", "120.00", "120.10")  # below the 6% stop
    worker.run_cycle()
    trade = _trade(services, account_id)
    assert trade["status"] == "closed" and trade["exit_reason"] == "STOP_LOSS"


@pytest.mark.parametrize(
    ("lag", "reason"),
    [(timedelta(seconds=60), "quote_stale_or_future"), (-timedelta(seconds=10), "future")],
)
def test_stale_and_future_quotes_are_rejected(nasdaq_auto, lag, reason):
    services, worker, quotes, clock, account_id = nasdaq_auto
    quotes.lag = lag
    assert worker.run_cycle()["state"] == "DATA_STALE"
    assert services.ledger.positions(account_id) == []
    assert reason in worker.events(5)[0]["detail"]["reason"]


def test_network_outage_is_data_stale_and_recovers(nasdaq_auto):
    services, worker, quotes, clock, account_id = nasdaq_auto
    quotes.fail = "fixture_connection_reset"
    assert worker.run_cycle()["state"] == "DATA_STALE"
    quotes.fail = None
    assert worker.run_cycle()["state"] == "AUTO_PAPER_RUNNING"


def test_insufficient_liquidity_never_oversizes(nasdaq_auto):
    services, worker, quotes, clock, account_id = nasdaq_auto
    quotes.set("AAPL", "130.00", "130.10", size="0.5")
    report = worker.run_cycle()
    assert report["state"] == "HOLD" and "position_size_below_minimum" in report["reason"]
    quotes.set("AAPL", "130.00", "130.10", size="3")
    worker.run_cycle()
    assert services.ledger.positions(account_id)[0]["quantity"] == "3"


@pytest.mark.parametrize(
    "at",
    [
        datetime(2026, 12, 25, 15, 0, tzinfo=UTC),  # Christmas holiday
        datetime(2026, 11, 27, 18, 30, tzinfo=UTC),  # 13:30 NY after the 13:00 early close
        datetime(2026, 12, 19, 15, 0, tzinfo=UTC),  # Saturday
    ],
)
def test_holiday_early_close_and_weekend_hold(nasdaq_auto, at):
    services, worker, quotes, clock, account_id = nasdaq_auto
    clock.set(at)
    report = worker.run_cycle()
    assert report["state"] == "HOLD" and "session_" in report["reason"]
    assert services.ledger.positions(account_id) == []


def test_worker_crash_is_error_and_stale_heartbeat_is_reported(nasdaq_auto):
    services, worker, quotes, clock, account_id = nasdaq_auto

    def boom(*_a, **_k):
        raise RuntimeError("fixture crash")

    original = worker.automation.cycle
    worker.automation.cycle = boom
    assert worker.run_cycle()["state"] == "ERROR"
    assert worker.events(1)[0]["kind"] == "error"
    worker.automation.cycle = original
    clock.set(clock.now() + timedelta(hours=1))
    status = worker.status()
    assert status["state"] == "ERROR" and status["reason"] == "worker_heartbeat_stale"


def test_reconciliation_blocks_when_ledger_and_trades_disagree(nasdaq_auto):
    services, worker, quotes, clock, account_id = nasdaq_auto
    from tests.test_risk_v2 import _order

    engine = services.markets.get("nasdaq")
    services.ledger._record_order(account_id, engine, _order("MSFT", qty="1"))
    report = worker.run_cycle()
    assert report["state"] == "BLOCKED"
    assert "position_without_auto_trade:MSFT" in report["reason"]


def test_activation_requires_exact_operator_phrase(nasdaq_auto, client):
    services, worker, quotes, clock, account_id = nasdaq_auto
    with pytest.raises(PermissionError):
        worker.activate(account_id, "yes", "note")
    with pytest.raises(ValueError):
        worker.activate(account_id, f"AUTO PAPER nasdaq {account_id}", " ")


def test_auto_paper_api_requires_auth_and_exact_confirmation(client, services):
    engine = services.markets.get("nasdaq")
    account = services.ledger.create_account(engine, "n", D("1000"), D("0"))
    unauth = client.post(
        "/api/auto-paper/nasdaq/activate",
        headers={"Authorization": "Bearer wrong"},
        json={"account_id": account["id"], "confirmation": "x", "note": "x"},
    )
    assert unauth.status_code == 401
    bad = client.post(
        "/api/auto-paper/nasdaq/activate",
        json={"account_id": account["id"], "confirmation": "yes", "note": "x"},
    )
    assert bad.status_code == 403
    ok = client.post(
        "/api/auto-paper/nasdaq/activate",
        json={
            "account_id": account["id"],
            "confirmation": f"AUTO PAPER nasdaq {account['id']}",
            "note": "operator approved paper only",
        },
    )
    # Correct phrase, but the market has no verified quote source: activation refused.
    assert ok.status_code == 409
    assert ok.json()["detail"] == "activation_blocked:execution_quote_source_not_configured"
    detail = client.get("/api/auto-paper/nasdaq").json()
    assert detail["status"]["enabled"] is False
    assert detail["blocker"] == "execution_quote_source_not_configured"
    # A refused market runs no cycle and places nothing.
    cycle = client.post("/api/auto-paper/nasdaq/cycle").json()
    assert cycle["cycle"]["state"] == "STOPPED" and cycle["cycle"]["reason"] == "not_activated"
    assert services.ledger.orders(account["id"]) == []
    assert client.get("/api/academy/feedback").json()["feedback_count"] == 0
    market = {m["id"]: m for m in client.get("/api/dashboard").json()["markets"]}["nasdaq"]
    assert market["auto_paper"] == "BLOCKED" and market["auto_account"] is None
    assert client.post("/api/auto-paper/nasdaq/stop", json={}).json()["state"] == "STOPPED"


def test_trailing_stop_only_tightens_and_records_excursion(nasdaq_auto):
    services, worker, quotes, clock, account_id = nasdaq_auto
    worker.run_cycle()
    trade = _trade(services, account_id)
    entry = D(trade["entry_price"])
    assert trade["trail_pct"] == "0.06" and trade["initial_stop_price"] == trade["stop_price"]
    assert trade["signal_score"] is not None and D(trade["risk_pct"]) > 0
    for bid, expected_stop in (("140.00", D("131.6")), ("138.00", D("131.6"))):
        clock.set(clock.now() + timedelta(seconds=30))
        quotes.set("AAPL", bid, str(D(bid) + D("0.10")))
        worker.run_cycle()
        trade = _trade(services, account_id)
        assert (
            trade["status"] == "open" and D(trade["stop_price"]) == expected_stop
        )  # never loosens
    clock.set(clock.now() + timedelta(seconds=30))
    quotes.set("AAPL", "131.00", "131.10")  # under the trailed stop, above the entry
    worker.run_cycle()
    trade = _trade(services, account_id)
    assert trade["status"] == "closed" and trade["exit_reason"] == "TRAILING_STOP"
    assert D(trade["exit_price"]) > entry
    with services.db.connection() as conn:
        row = conn.execute(
            "SELECT * FROM academy_feedback WHERE trade_id=?", (trade["id"],)
        ).fetchone()
    assert D(row["mfe_pct"]) == ((D("140.00") - entry) / entry * 100).quantize(D("0.0001"))
    assert D(row["mae_pct"]) <= 0
    assert row["entry_reason"].startswith("SMA20_ABOVE_SMA50") and row["signal_score"] is not None


def test_academy_v2_marks_live_paper_sources_and_refuses_duplicates(nasdaq_auto):
    """V2.0.025: each live row says LIVE_QUOTE_PAPER and its fill sources; no duplicate feedback."""
    services, worker, quotes, clock, account_id = nasdaq_auto
    worker.run_cycle()
    clock.set(clock.now() + timedelta(seconds=30))
    quotes.set("AAPL", "146.00", "146.10")
    worker.run_cycle()
    trade = _trade(services, account_id)
    assert trade["status"] == "closed"
    with services.db.transaction() as conn:
        academy.record_feedback(conn, trade["id"], "2026-12-15T15:10:00+00:00")  # replayed
    with services.db.connection() as conn:
        rows = conn.execute(
            "SELECT * FROM academy_feedback WHERE trade_id=?", (trade["id"],)
        ).fetchall()
    assert len(rows) == 1
    row = rows[0]
    assert row["execution_mode"] == "LIVE_QUOTE_PAPER"
    assert row["entry_source"] == "fixture:quotes" and row["exit_source"] == "fixture:quotes"
