from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest

from alodbe.data.base import DataSourceError
from alodbe.data.solana_observations import WSOL_MINT, PoolObservation, SolanaPoolObservations
from alodbe.markets.bealod_shadow import BealodShadow, Watch, parse_watches
from alodbe.markets.bealod_strategy import assess
from alodbe.services import build_services

D = Decimal
MINT = "A" * 32
PAIR = "B" * 32
WATCH = Watch(MINT, PAIR, WSOL_MINT)


def observation(clock, price="1"):
    return PoolObservation(MINT, PAIR, WSOL_MINT, D(price), None, D("5000"), clock.now())


def test_causal_signal_ignores_latest_price(clock):
    samples = []
    for i in range(6):
        samples.append(observation(clock, str(D("1") + D("0.01") * i)))
        clock.set(clock.now() + timedelta(seconds=60))
    decision = assess(samples, clock.now())
    assert decision.state == "LONG_BIAS"
    assert not decision.executable
    changed = [*samples[:-1], replace(samples[-1], price_usd=D("0.01"))]
    assert assess(changed, clock.now()) == decision
    mixed = [*samples[:-1], replace(samples[-1], pair_address="C" * 32)]
    assert assess(mixed, clock.now()).reason == "MIXED_POOL_OR_SOURCE"
    assert assess(samples, clock.now() + timedelta(seconds=181)).reason == "STALE_OR_FUTURE"


def test_shadow_collector_persists_observations_without_orders(services, clock):
    calls = []
    fail = False

    def fetch(mint):
        if fail:
            raise DataSourceError("test_source_failed")
        calls.append(mint)
        return [
            {
                "chainId": "solana",
                "baseToken": {"address": MINT},
                "quoteToken": {"address": WSOL_MINT},
                "pairAddress": PAIR,
                "priceUsd": str(D("1") + D("0.01") * len(calls)),
                "liquidity": {"usd": D("5000")},
            }
        ]

    provider = SolanaPoolObservations(clock, fetch=fetch, monotonic=lambda: clock.now().timestamp())
    shadow = BealodShadow(services.db, clock, provider, (WATCH,))
    for _ in range(6):
        assert shadow.scan_once() == "OBSERVED"
        assert shadow.scan_once() == "NOT_DUE"
        clock.set(clock.now() + timedelta(seconds=60))
    recreated = BealodShadow(services.db, clock, provider, (WATCH,))
    report = recreated.status()
    assert report["max_open_positions"] == 5
    assert report["watches"][0]["decision"]["state"] == "LONG_BIAS"
    assert report["watches"][0]["decision"]["observations"] == 6
    assert not report["worker_running"]
    assert not report["execution_enabled"]
    assert not report["market_timestamp_verified"]
    assert len(calls) == 6
    fail = True
    assert recreated.scan_once() == "SOURCE_UNAVAILABLE"
    assert recreated.status()["watches"][0]["decision"]["state"] == "HOLD"
    with services.db.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM paper_orders").fetchone()[0] == 0


def test_shadow_rejects_unconfigured_auto_scan(settings, clock):
    cfg = replace(settings, bealod_auto_scan=True)
    with pytest.raises(ValueError, match="bealod_auto_scan_requires"):
        build_services(cfg, clock=clock)


def test_watchlist_is_bounded_and_explicit():
    encoded = ":".join(WATCH.key)
    assert parse_watches((encoded,)) == (WATCH,)
    with pytest.raises(ValueError, match="duplicate_bealod_watch_mint"):
        parse_watches((encoded, encoded))
    with pytest.raises(ValueError, match="bealod_watchlist_limit"):
        parse_watches((encoded,) * 11)
    with pytest.raises(ValueError, match="bealod_watch_requires"):
        parse_watches((MINT,))


def test_shadow_endpoint_default_is_disabled(client):
    result = client.get("/api/markets/bealod_solana/shadow")
    assert result.status_code == 200
    body = result.json()
    assert body["max_open_positions"] == 5
    assert not body["source_configured"]
    assert not body["auto_scan_requested"]
    assert not body["worker_running"]
    assert not body["execution_enabled"]
    assert body["watches"] == []
