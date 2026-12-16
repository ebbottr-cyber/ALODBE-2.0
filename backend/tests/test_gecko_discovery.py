"""V2.0.025 GeckoTerminal discovery + DEX Screener fallback for the BEALOD scanner.

FIXTURE tests only: payloads are shaped like GeckoTerminal / DEX Screener responses and
no request leaves the process. None of these is a real-connection test.
"""

from __future__ import annotations

import io
from datetime import UTC, datetime, timedelta
from email.message import Message
from urllib.error import HTTPError

import pytest

from alodbe.markets.bealod_scanner import (
    REAL_TRADE_LIMITS,
    BealodScanner,
    ScanLimits,
)
from alodbe.markets.bealod_strategy import LEGACY_BUDGET_USD
from alodbe.markets.gecko_discovery import NEW_POOLS_URL, TRENDING_URL, normalize_pools
from tests.test_bealod_scanner import GOOD, HOOK, POOLS, THIN, WSOL, Quotes, _mint_account, _pair


def gecko_pool(mint, *, reserve="200000", volume="500000", buys=400, sells=300, age_h=72):
    created = (datetime(2026, 12, 15, 15, tzinfo=UTC) - timedelta(hours=age_h)).isoformat()
    return {
        "id": f"solana_{POOLS[mint]}",
        "type": "pool",
        "attributes": {
            "address": POOLS[mint],
            "base_token_price_usd": "0.0105",
            "reserve_in_usd": reserve,
            "volume_usd": {"h24": volume},
            "transactions": {"h24": {"buys": buys, "sells": sells}},
            "pool_created_at": created.replace("+00:00", "Z"),
        },
        "relationships": {
            "base_token": {"data": {"id": f"solana_{mint}"}},
            "quote_token": {"data": {"id": f"solana_{WSOL}"}},
            "dex": {"data": {"id": "raydium"}},
        },
    }


def test_gecko_parser_maps_fields_and_skips_malformed_rows():
    bad_network = gecko_pool(GOOD)
    bad_network["relationships"]["base_token"]["data"]["id"] = "eth_" + GOOD
    naive_time = gecko_pool(THIN)
    naive_time["attributes"]["pool_created_at"] = "2026-12-12T15:00:00"
    negative = gecko_pool(HOOK, buys=-1)
    missing = gecko_pool(HOOK)
    del missing["attributes"]["reserve_in_usd"]
    rows = normalize_pools(
        {"data": [gecko_pool(GOOD), bad_network, naive_time, negative, missing, None, "x"]}
    )
    assert len(rows) == 1
    row = rows[0]
    assert row["baseToken"]["address"] == GOOD and row["quoteToken"]["address"] == WSOL
    assert row["pairAddress"] == POOLS[GOOD] and row["dexId"] == "raydium"
    assert row["txns"]["h24"] == {"buys": 400, "sells": 300}
    assert row["pairCreatedAt"] == int(datetime(2026, 12, 12, 15, tzinfo=UTC).timestamp() * 1000)
    for payload in (None, [], {"data": {}}, {"errors": []}):
        with pytest.raises(ValueError, match="invalid_gecko_pool_payload"):
            normalize_pools(payload)


def _http(code, retry_after=None):
    headers = Message()
    if retry_after is not None:
        headers["Retry-After"] = str(retry_after)
    return HTTPError("https://example.invalid", code, "refused", headers, io.BytesIO(b""))


def _scanner(services, clock, get, *, gecko=True, now=None):
    accounts = {GOOD: _mint_account(), THIN: _mint_account(), HOOK: _mint_account()}
    t = {"now": 0.0}
    scanner = BealodScanner(
        services.db,
        clock,
        Quotes(),
        get_json=get,
        rpc=lambda method, params: accounts[params[0]],
        sleep=lambda s: None,
        gecko_approved=gecko,
        dex_approved=True,
        monotonic=lambda: t["now"],
    )
    return scanner, t


def test_gecko_trending_and_new_pools_are_deduplicated(services, clock):
    calls = []

    def get(url):
        calls.append(url)
        if url == TRENDING_URL:
            return {"data": [gecko_pool(GOOD), gecko_pool(THIN, reserve="5000")]}
        if url == NEW_POOLS_URL:
            return {"data": [gecko_pool(GOOD), gecko_pool(HOOK, age_h=2)]}
        raise AssertionError(f"DEX Screener must not be called: {url}")

    scanner, _ = _scanner(services, clock, get)
    result = scanner.scan()
    assert calls == [TRENDING_URL, NEW_POOLS_URL]
    assert result["source"] == "geckoterminal" and result["candidates"] == 3
    rows = {r["mint"]: r for r in scanner.candidates()}
    assert rows[GOOD]["status"] == "eligible"
    # Existing filters still apply to GeckoTerminal candidates.
    assert rows[THIN]["reasons"] == ["liquidity_below_minimum"]
    assert rows[HOOK]["reasons"] == ["pool_too_new"]
    assert result["sources"]["geckoterminal"]["state"] == "OK"


@pytest.mark.parametrize("code", [403, 429])
def test_gecko_refusal_falls_back_to_dexscreener_and_pauses(services, clock, code):
    calls = []

    def get(url):
        calls.append(url)
        if "geckoterminal" in url:
            raise _http(code, retry_after=1200 if code == 429 else None)
        if "token-profiles" in url:
            return [{"chainId": "solana", "tokenAddress": GOOD}]
        return [_pair(GOOD, now=clock.now())]

    scanner, t = _scanner(services, clock, get)
    result = scanner.scan()
    assert result["source"] == "dexscreener" and result["candidates"] == 1
    assert calls[0] == TRENDING_URL and NEW_POOLS_URL not in calls  # no hammering
    assert result["source_errors"] == [f"geckoterminal:HTTPError:{code}"]
    health = scanner.sources()["geckoterminal"]
    assert health["state"] == "PAUSED_RATE_LIMIT"
    assert health["paused_seconds"] == (1200 if code == 429 else 600)
    calls.clear()
    scanner.scan()  # still paused: GeckoTerminal is not contacted at all
    assert not any("geckoterminal" in u for u in calls)
    t["now"] = 1300.0
    calls.clear()
    scanner.scan()
    assert calls[0] == TRENDING_URL


def test_gecko_timeout_and_malformed_data_fall_back(services, clock):
    def get(url):
        if url == TRENDING_URL:
            raise TimeoutError("slow")
        if url == NEW_POOLS_URL:
            return {"unexpected": True}
        if "token-profiles" in url:
            return [{"chainId": "solana", "tokenAddress": GOOD}]
        return [_pair(GOOD, now=clock.now())]

    scanner, _ = _scanner(services, clock, get)
    result = scanner.scan()
    assert result["source"] == "dexscreener"
    assert result["source_errors"] == ["geckoterminal:TimeoutError:", "geckoterminal:ValueError:"]
    assert scanner.sources()["geckoterminal"]["state"] == "DEGRADED"


def test_gecko_is_not_used_without_its_own_approval(services, clock):
    calls = []

    def get(url):
        calls.append(url)
        if "token-profiles" in url:
            return [{"chainId": "solana", "tokenAddress": GOOD}]
        return [_pair(GOOD, now=clock.now())]

    scanner, _ = _scanner(services, clock, get, gecko=False)
    result = scanner.scan()
    assert not any("geckoterminal" in u for u in calls)
    assert result["sources"]["geckoterminal"] == {"state": "NOT_APPROVED"}


def test_both_sources_down_reports_unavailable(services, clock):
    def get(url):
        raise _http(429)

    scanner, _ = _scanner(services, clock, get)
    result = scanner.scan()
    assert result["status"] == "SOURCE_UNAVAILABLE"
    assert scanner.candidates() == []


def test_round_trip_uses_real_paper_trade_size(services):
    assert REAL_TRADE_LIMITS.round_trip_usd == LEGACY_BUDGET_USD
    # every other filter keeps its existing threshold
    base = ScanLimits()
    assert (
        REAL_TRADE_LIMITS.min_liquidity_usd,
        REAL_TRADE_LIMITS.min_volume_h24_usd,
        REAL_TRADE_LIMITS.min_txns_h24,
        REAL_TRADE_LIMITS.min_age,
        REAL_TRADE_LIMITS.max_round_trip_loss,
    ) == (
        base.min_liquidity_usd,
        base.min_volume_h24_usd,
        base.min_txns_h24,
        base.min_age,
        base.max_round_trip_loss,
    )
    assert services.bealod_watchlist is None  # not approved in the default settings
