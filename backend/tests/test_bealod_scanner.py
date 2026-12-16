"""BEALOD scanner: market filters, mint risk checks, round trip, dynamic watchlist.

All payloads are fixtures shaped like DEX Screener / Solana RPC responses.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from alodbe.data.base import DataSourceError
from alodbe.markets.bealod_intents import SizedPoolQuote
from alodbe.markets.bealod_scanner import (
    TOKEN_2022_PROGRAM,
    TOKEN_PROGRAM,
    BealodScanner,
    BealodWatchlistService,
    merge_watchlist,
)
from alodbe.markets.bealod_shadow import BealodShadow, Watch

D = Decimal
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
WSOL = "So11111111111111111111111111111111111111112"
GOOD = "7GCihgDB8fe6KNjn2MYtkzZcRjQy3t9GHdC8uHYmW2hr"
FROZEN = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"
THIN = "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN"
HOOK = "HZ1JovNiVvGrGNiiYvEozEVgZ58xaU3RKwX8eACQBCt3"
POOLS = {
    GOOD: "58oQChx4yWmvKdwLLZzBi4ChoCc2fqCUWBkwMihLYQo2",
    FROZEN: "4k3Dyjzvzp8eMZWUXbBCjEvwSkkk59S5iCNLY3QrkX6R",
    THIN: "2QdhepnKRTLjjSqPL1PtKNwqrUkoLee5Gqs8bvZhRdMv",
    HOOK: "8sLbNZoA1cfnvMJLPfp98ZLAnFSYCFApfJKMbiXNLwxj",
}


def _pair(mint, quote=WSOL, liquidity=200_000, volume=500_000, txns=(400, 300), age_h=72, now=None):
    created = int(
        ((now or datetime(2026, 12, 15, tzinfo=UTC)) - timedelta(hours=age_h)).timestamp() * 1000
    )
    return {
        "chainId": "solana",
        "dexId": "raydium",
        "pairAddress": POOLS[mint],
        "baseToken": {"address": mint, "symbol": "X"},
        "quoteToken": {"address": quote},
        "priceUsd": "0.01",
        "liquidity": {"usd": liquidity},
        "volume": {"h24": volume},
        "txns": {"h24": {"buys": txns[0], "sells": txns[1]}},
        "pairCreatedAt": created,
    }


def _mint_account(freeze=None, mint_auth=None, program=TOKEN_PROGRAM, extensions=None):
    info = {"decimals": 6, "mintAuthority": mint_auth, "freezeAuthority": freeze}
    if extensions is not None:
        info["extensions"] = extensions
    return {"value": {"owner": program, "data": {"parsed": {"info": info}}}}


class Quotes:
    def __init__(self, loss="0.02"):
        self.loss = D(loss)

    def buy_quote(self, watch, usd):
        return SizedPoolQuote(
            watch.mint,
            watch.pair_address,
            watch.quote_mint,
            "buy",
            D(5000),
            usd / D(5000),
            datetime.now(UTC),
            "jup",
            "slot:1:x",
        )

    def sell_quote(self, watch, qty):
        price = D(50) / D(5000) * (1 - self.loss)
        return SizedPoolQuote(
            watch.mint,
            watch.pair_address,
            watch.quote_mint,
            "sell",
            qty,
            price,
            datetime.now(UTC),
            "jup",
            "slot:2:x",
        )


def _scanner(services, clock, quotes=None, accounts=None):
    now = clock.now()
    pairs = [
        _pair(GOOD, now=now),
        _pair(FROZEN, quote=USDC, now=now),
        _pair(THIN, liquidity=5_000, now=now),
        _pair(HOOK, now=now),
        {
            **_pair(GOOD, now=now),
            "pairAddress": "Bx1oaQb8pJ3nCrPQaTqNvj1G6R1xr3hVxJ2nfwJ3cPqm",
            "liquidity": {"usd": 1000},
        },  # smaller pool of the same mint is ignored
    ]
    accounts = accounts or {
        GOOD: _mint_account(),
        FROZEN: _mint_account(freeze="Auth1111111111111111111111111111111111111111"),
        HOOK: _mint_account(
            program=TOKEN_2022_PROGRAM, extensions=[{"extension": "transferHook", "state": {}}]
        ),
    }

    def get(url):
        if "token-profiles" in url:
            return [{"chainId": "solana", "tokenAddress": m} for m in (GOOD, FROZEN, THIN, HOOK)]
        return pairs

    def rpc(method, params):
        assert method == "getAccountInfo" and params[1] == {"encoding": "jsonParsed"}
        return accounts[params[0]]

    return BealodScanner(
        services.db, clock, quotes, get_json=get, rpc=rpc, sleep=lambda s: None, dex_approved=True
    )


def test_scan_classifies_tokens_and_never_hides_unverified_checks(services, clock):
    scanner = _scanner(services, clock, Quotes())
    assert scanner.scan()["by_status"] == {"eligible": 1, "rejected": 3}
    rows = {r["mint"]: r for r in scanner.candidates()}
    assert rows[GOOD]["status"] == "eligible" and rows[GOOD]["pair_address"] == POOLS[GOOD]
    assert rows[GOOD]["round_trip_loss"] == "0.0200"
    assert "sell_transaction_not_simulated" in rows[GOOD]["unverified"]
    assert rows[FROZEN]["reasons"] == ["freeze_authority_active"]
    assert rows[THIN]["reasons"] == ["liquidity_below_minimum"]
    assert rows[HOOK]["reasons"] == ["risky_token_extension"]
    assert rows[HOOK]["risky_extensions"] == ["transferHook"]
    assert scanner.eligible_watches() == [Watch(GOOD, POOLS[GOOD], WSOL)]


def test_round_trip_loss_rejects_honeypot_like_pools(services, clock):
    scanner = _scanner(services, clock, Quotes(loss="0.30"))
    scanner.scan()
    rows = {r["mint"]: r for r in scanner.candidates()}
    assert rows[GOOD]["reasons"] == ["round_trip_loss_too_high"]
    assert scanner.eligible_watches() == []


def test_without_quote_source_nothing_is_eligible(services, clock):
    scanner = _scanner(services, clock, None)
    scanner.scan()
    rows = {r["mint"]: r for r in scanner.candidates()}
    assert rows[GOOD]["status"] == "unverified"
    assert "round_trip_quote_source_not_approved" in rows[GOOD]["unverified"]


def test_watchlist_never_drops_a_held_mint(services, clock):
    held = Watch(THIN, POOLS[THIN], WSOL)
    static = (Watch(HOOK, POOLS[HOOK], WSOL),)
    eligible = [Watch(GOOD, POOLS[GOOD], WSOL)]
    merged = merge_watchlist(static, (held,), {THIN}, eligible)
    assert merged == (held, static[0], eligible[0])
    shadow = BealodShadow(services.db, clock, None, (held,), dynamic_watchlist=True)
    service = BealodWatchlistService(
        _scanner(services, clock, Quotes()), shadow, (), lambda: {THIN}
    )
    result = service.refresh()
    assert result["status"] == "SCANNED" and shadow.watches()[0] == held
    assert Watch(GOOD, POOLS[GOOD], WSOL) in shadow.watches()
    with pytest.raises(ValueError):
        shadow.set_watches((held, held))


def test_scan_source_failure_keeps_previous_watchlist(services, clock):
    def broken(url):
        raise OSError("down")

    scanner = BealodScanner(
        services.db, clock, None, get_json=broken, rpc=lambda *a: None, dex_approved=True
    )
    assert scanner.scan()["status"] == "SOURCE_UNAVAILABLE"


def test_unapproved_discovery_never_calls_provider(services, clock):
    def unexpected(_url):
        pytest.fail("an unapproved source was contacted")

    scanner = BealodScanner(services.db, clock, None, get_json=unexpected)
    assert scanner.scan()["status"] == "SOURCE_NOT_APPROVED"
    assert scanner.sources()["dexscreener"]["state"] == "NOT_APPROVED"


def test_risk_budget_rotates_after_rpc_failure_and_restart(services, clock):
    scanner = _scanner(services, clock, Quotes())
    scanner.limits = replace(scanner.limits, max_risk_checks=1)
    attempts = []

    def rpc(_method, params):
        attempts.append(params[0])
        if len(attempts) == 1:
            raise OSError("connection failed")
        return _mint_account()

    scanner._rpc = rpc
    assert scanner.scan()["status"] == "SCANNED"
    first = next(row for row in scanner.candidates() if row["mint"] == attempts[0])
    assert first["status"] == "unverified"
    assert first["risk_attempted_at"] and first["checked_at"] is None
    restarted = _scanner(services, clock, Quotes())
    restarted.limits = scanner.limits
    restarted._rpc = rpc
    clock.set(clock.now() + timedelta(minutes=10))
    assert restarted.scan()["status"] == "SCANNED"
    assert len(set(attempts)) == 2


def test_alternate_pool_only_selected_after_exact_round_trip(services, clock):
    alternate = "Bx1oaQb8pJ3nCrPQaTqNvj1G6R1xr3hVxJ2nfwJ3cPqm"
    pools = [
        _pair(GOOD, now=clock.now()),
        {**_pair(GOOD, liquidity=100_000, now=clock.now()), "pairAddress": alternate},
    ]

    class PinnedQuotes(Quotes):
        def buy_quote(self, watch, usd):
            if watch.pair_address != alternate:
                raise DataSourceError("bealod_quote_pool_mismatch")
            return super().buy_quote(watch, usd)

    scanner = BealodScanner(
        services.db,
        clock,
        PinnedQuotes(),
        dex_approved=True,
        sleep=lambda _: None,
        rpc=lambda *_: _mint_account(),
        get_json=lambda url: (
            [{"chainId": "solana", "tokenAddress": GOOD}] if "token-profiles" in url else pools
        ),
    )
    assert scanner.scan()["by_status"] == {"eligible": 1}
    assert scanner.eligible_watches() == [Watch(GOOD, alternate, WSOL)]
    scanner.check_entry(Watch(GOOD, alternate, WSOL))
    scanner._rpc = lambda *_: _mint_account(freeze="active")
    with pytest.raises(DataSourceError, match="freeze_authority_active"):
        scanner.check_entry(Watch(GOOD, alternate, WSOL))
