from dataclasses import replace
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from alodbe.data.base import DataSourceError
from alodbe.data.binance_quotes import BinancePublicQuotes
from alodbe.data.solana_observations import WSOL_MINT, SolanaPoolObservations
from alodbe.main import create_app
from alodbe.services import build_services

MINT = "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN"
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"


def pair(address="A" * 32, quote_mint=WSOL_MINT):
    return {
        "chainId": "solana",
        "pairAddress": address,
        "baseToken": {"address": MINT},
        "quoteToken": {"address": quote_mint},
        "priceNative": "0.01",
        "priceUsd": "1.25",
        "liquidity": {"usd": Decimal("5000")},
    }


def test_solana_observations_preserve_currency_and_no_execution(clock):
    wrong_chain = {**pair("C" * 32), "chainId": "ethereum"}
    wrong_base = {**pair("D" * 32), "baseToken": {"address": USDC}}
    payload = [pair(), pair("B" * 32, USDC), wrong_chain, wrong_base, pair()]
    provider = SolanaPoolObservations(clock, fetch=lambda mint: payload)
    pools = provider.observe(MINT)
    assert len(pools) == 2
    assert pools[0].price_sol == Decimal("0.01")
    assert pools[1].price_sol is None
    assert all(p.price_usd == Decimal("1.25") for p in pools)
    assert all(p.retrieved_at == clock.now() and not p.executable for p in pools)


def test_invalid_and_rate_limited_solana_requests(clock):
    calls = []

    def fetch(mint):
        calls.append(mint)
        return [pair()]

    provider = SolanaPoolObservations(clock, fetch=fetch, monotonic=lambda: 1.0)
    with pytest.raises(DataSourceError, match="invalid_solana_mint"):
        provider.observe("../unsafe")
    assert calls == []
    provider.observe(MINT)
    with pytest.raises(DataSourceError, match="solana_observation_rate_limited"):
        provider.observe(MINT)
    assert calls == [MINT]


def test_overlarge_solana_payload_rejected(clock):
    provider = SolanaPoolObservations(clock, fetch=lambda mint: [pair()] * 101)
    with pytest.raises(DataSourceError, match="invalid_or_overlarge_solana_pool_response"):
        provider.observe(MINT)


def test_observations_disabled_by_default(client):
    status = client.get("/api/data/observations").json()
    assert all(not market["configured"] for market in status.values())
    assert client.get("/api/data/observations/binance/BTCUSDT?side=buy").status_code == 503
    assert client.get(f"/api/data/observations/solana/{MINT}").status_code == 503


def test_approved_observation_api_never_enables_execution(settings, clock):
    cfg = replace(
        settings, binance_observations_approved=True, solana_observations_approved=True
    )
    svc = build_services(cfg, clock=clock)
    svc.binance_observations = BinancePublicQuotes(
        fetch=lambda symbol: {
            "symbol": symbol,
            "bidPrice": "100",
            "askPrice": "101",
            "bidQty": "5",
            "askQty": "5",
            "time": int(clock.now().timestamp() * 1000),
        }
    )
    svc.solana_observations = SolanaPoolObservations(clock, fetch=lambda mint: [pair()])
    headers = {"Authorization": f"Bearer {cfg.access_token}"}
    with TestClient(create_app(services=svc), headers=headers) as client:
        status = client.get("/api/data/observations").json()
        assert all(m["configured"] and not m["execution_enabled"] for m in status.values())
        response = client.get("/api/data/observations/binance/BTCUSDT?side=buy")
        assert response.status_code == 200
        assert response.json()["price"] == "101"
        assert response.json()["executable"] is False
        response = client.get(f"/api/data/observations/solana/{MINT}")
        assert response.status_code == 200
        assert response.json()["pools"][0]["price_sol"] == "0.01"
        assert response.json()["market_timestamp_verified"] is False
        assert not svc.quotes.is_configured("binance_futures")
        assert not svc.quotes.is_configured("bealod_solana")
        account = client.post(
            "/api/paper/accounts",
            json={"name": "test", "market_id": "binance_futures", "initial_cash": "1000"},
        ).json()
        response = client.post(
            f"/api/paper/accounts/{account['id']}/orders",
            json={"symbol": "BTCUSDT", "side": "buy", "quantity": "0.01"},
        )
        assert response.status_code == 503
        assert svc.ledger.orders(account["id"]) == []
