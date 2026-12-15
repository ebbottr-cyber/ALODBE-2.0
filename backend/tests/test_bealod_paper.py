from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest

from alodbe.data.base import DataSourceError
from alodbe.data.solana_observations import WSOL_MINT, SolanaPoolObservations
from alodbe.markets.bealod_intents import BealodPaperIntent, SizedPoolQuote
from alodbe.markets.bealod_paper import BealodPaperCycle
from alodbe.markets.bealod_shadow import BealodShadow, Watch
from alodbe.paper.ledger import LedgerError

D = Decimal
MINT = "A" * 32
PAIR = "B" * 32
WATCH = Watch(MINT, PAIR, WSOL_MINT)


class FixtureSizeQuotes:
    """Deterministic offline fixture, never registered by the application."""

    source_id = "test-size-quote"

    def __init__(self, clock):
        self.clock = clock
        self.calls = 0
        self.exit_price = D("1")

    def make_quote(self, watch, side, qty, price):
        self.calls += 1
        return SizedPoolQuote(
            *watch.key,
            side,
            qty,
            price,
            self.clock.now(),
            self.source_id,
            f"fixture-{self.calls}",
        )

    def buy_quote(self, watch, max_notional_usd):
        assert max_notional_usd < D("100")
        return self.make_quote(watch, "buy", D("90"), D("1"))

    def sell_quote(self, watch, quantity):
        return self.make_quote(watch, "sell", quantity, self.exit_price)


@pytest.fixture
def setup_paper(services, clock):
    engine = services.markets.get("bealod_solana")
    account = services.ledger.create_account(engine, "research", D("10000"), D("30"))
    assert account["currency"] == "USD"
    provider = FixtureSizeQuotes(clock)
    return engine, account["id"], provider


@pytest.fixture
def shadow(services, clock):
    calls = 0

    def fetch(mint):
        nonlocal calls
        calls += 1
        return [
            {
                "chainId": "solana",
                "baseToken": {"address": MINT},
                "quoteToken": {"address": WSOL_MINT},
                "pairAddress": PAIR,
                "priceUsd": str(D("1") + D("0.01") * calls),
                "liquidity": {"usd": D("5000")},
            }
        ]

    provider = SolanaPoolObservations(clock, fetch=fetch, monotonic=lambda: clock.now().timestamp())
    svc = BealodShadow(services.db, clock, provider, (WATCH,))
    for _ in range(6):
        assert svc.scan_once() == "OBSERVED"
        clock.set(clock.now() + timedelta(seconds=60))
    return svc


def test_cycle_opens_and_closes_only_paper_with_costs(services, clock, setup_paper, shadow):
    engine, account_id, provider = setup_paper
    cycle = BealodPaperCycle(services.ledger, engine, clock, shadow, account_id, provider)
    first = cycle.run_once()["results"][0]
    assert first["status"] == "FILLED" and first["reason"] == "LONG_BIAS"
    pos = services.ledger.positions(account_id)[0]
    assert D(pos["quantity"]) == D("90")
    assert D(pos["avg_price"]) == D("1.005")
    assert D(services.ledger.get_account(account_id)["cash"]) == D("9909.27865")
    assert cycle.run_once()["results"][0]["reason"] == "NO_EXIT_TRIGGER"
    provider.exit_price = D("1.1")
    result = cycle.run_once()["results"][0]
    assert result["status"] == "FILLED" and result["reason"] == "TAKE_PROFIT"
    assert services.ledger.get_account(account_id)["open_positions"] == 0
    assert D(services.ledger.get_account(account_id)["cash"]) == D("10007.488135")
    assert cycle.run_once()["results"][0]["reason"] == "duplicate_bealod_paper_intent"
    assert len(services.ledger.orders(account_id)) == 2
    with services.db.connection() as conn:
        rows = conn.execute(
            "SELECT raw_price_usd,reason FROM bealod_paper_intents ORDER BY order_id"
        ).fetchall()
        assert [tuple(row) for row in rows] == [("1", "LONG_BIAS"), ("1.1", "TAKE_PROFIT")]


def test_cycle_stays_blocked_without_size_quote_provider(services, clock, setup_paper, shadow):
    engine, account_id, _ = setup_paper
    cycle = BealodPaperCycle(services.ledger, engine, clock, shadow, account_id)
    assert cycle.run_once()["reason"] == "SIZE_QUOTE_PROVIDER_NOT_CONFIGURED"
    assert not services.ledger.orders(account_id)


def test_stop_loss_can_use_fresh_sell_quote_after_observations_age(
    services, clock, setup_paper, shadow
):
    engine, account_id, provider = setup_paper
    cycle = BealodPaperCycle(services.ledger, engine, clock, shadow, account_id, provider)
    assert cycle.run_once()["results"][0]["status"] == "FILLED"
    clock.set(clock.now() + timedelta(minutes=10))
    provider.exit_price = D("0.9")
    outcome = cycle.run_once()["results"][0]
    assert outcome["status"] == "FILLED" and outcome["reason"] == "STOP_LOSS"


def test_atomic_risk_cap_and_explicit_currency(services, clock, setup_paper):
    engine, account_id, provider = setup_paper
    for letter in "ACDEFG":
        watch = Watch(letter * 32, PAIR, WSOL_MINT)
        quote = provider.buy_quote(watch, D("99"))
        intent = BealodPaperIntent(quote, D("0"), clock.now(), "LONG_BIAS")
        result = services.ledger.place_bealod_order(account_id, engine, intent)
        if letter != "G":
            assert result.status == "filled"
        else:
            assert result.status == "rejected"
            assert "max_open_positions_reached" in result.decision.reasons
    assert services.ledger.get_account(account_id)["open_positions"] == 5
    with services.db.transaction() as conn:
        conn.execute("UPDATE paper_accounts SET currency='SOL' WHERE id=?", (account_id,))
    q = provider.buy_quote(Watch("H" * 32, PAIR, WSOL_MINT), D("99"))
    with pytest.raises(LedgerError, match="account_currency_mismatch"):
        services.ledger.place_bealod_order(
            account_id, engine, BealodPaperIntent(q, D("0"), clock.now(), "LONG_BIAS")
        )
    assert services.ledger.get_account(account_id)["currency"] == "SOL"


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"quantity": D("100")}, "bealod_entry_budget_exceeded"),
        ({"currency": "SOL"}, "bealod_quote_currency_or_side_mismatch"),
        ({"source_id": "dexscreener_solana_pools"}, "bealod_size_quote_provenance_required"),
    ],
)
def test_size_quote_guards(services, clock, setup_paper, changes, reason):
    engine, account_id, provider = setup_paper
    q = replace(provider.buy_quote(WATCH, D("99")), **changes)
    with pytest.raises(DataSourceError, match=reason):
        services.ledger.place_bealod_order(
            account_id, engine, BealodPaperIntent(q, D("0"), clock.now(), "LONG_BIAS")
        )
    assert not services.ledger.orders(account_id)


def test_stale_quote_and_different_pool_are_rejected(services, clock, setup_paper):
    engine, account_id, provider = setup_paper
    q = provider.buy_quote(WATCH, D("99"))
    stale = replace(q, observed_at=clock.now() - timedelta(seconds=16))
    with pytest.raises(DataSourceError, match="quote_stale_or_future"):
        services.ledger.place_bealod_order(
            account_id, engine, BealodPaperIntent(stale, D("0"), clock.now(), "LONG_BIAS")
        )
    services.ledger.place_bealod_order(
        account_id, engine, BealodPaperIntent(q, D("0"), clock.now(), "LONG_BIAS")
    )
    different = Watch(MINT, "C" * 32, WSOL_MINT)
    sell = provider.make_quote(different, "sell", D("90"), D("2"))
    with pytest.raises(DataSourceError, match="bealod_position_pool_mismatch"):
        services.ledger.place_bealod_order(
            account_id, engine, BealodPaperIntent(sell, D("90"), None, "TAKE_PROFIT")
        )
    assert services.ledger.get_account(account_id)["open_positions"] == 1


def test_generic_api_cannot_bypass_size_quote(client, setup_paper):
    _, account_id, _ = setup_paper
    result = client.post(
        f"/api/paper/accounts/{account_id}/orders",
        json={"symbol": MINT, "side": "buy", "quantity": "1"},
    )
    assert result.status_code == 503
    assert result.json()["detail"] == "bealod_execution_requires_size_quote"
