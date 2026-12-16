from decimal import Decimal

from fastapi.testclient import TestClient

from alodbe.data.quotes import ExecutionQuote
from alodbe.main import create_app
from alodbe.services import build_services


def test_liveness_and_readiness(client):
    assert client.get("/api/health").json()["status"] == "ok"
    r = client.get("/api/health/ready")
    assert r.status_code == 200 and r.json()["database"]["journal_mode"] == "wal"


def test_detailed_health_is_honest(client, services):
    body = client.get("/api/health/detailed").json()
    assert body["status"] == "ok"
    assert body["trading_mode"] == "paper"
    assert body["live_trading_enabled"] is False
    assert body["ai_integrations_ready"] == sum(
        i.status().value == "ready" for i in services.integrations.all()
    )
    assert body["ai_office"] == "not_connected"
    assert len(body["markets"]) == 6
    # empty CSV directory -> no engine may claim to be ready
    assert {m["state"] for m in body["markets"]} == {"no_data_source"}
    assert body["runtime"]["port"] == 8710
    assert body["data_sources"][0]["state"] == "not_configured"


def test_markets_endpoints(client):
    markets = client.get("/api/markets").json()
    assert [m["id"] for m in markets] == [
        "binance_futures",
        "bealod_solana",
        "bist",
        "nasdaq",
        "nyse",
        "xetra",
    ]
    assert all(m["live_trading"] is False for m in markets)
    assert all(m["execution_quote_configured"] is False for m in markets)
    assert client.get("/api/markets/bist").json()["quote_currency"] == "TRY"
    assert client.get("/api/markets/hyperliquid").status_code == 404


def test_risk_endpoints(client):
    risk = client.get("/api/risk").json()
    assert risk["kill_switch_active"] is False
    assert risk["external_markets"] == ["binance_futures"]
    assert risk["external_risk_linked"] is False
    assert risk["kill_switch_scope"] == "alodbe_internal_paper_only"
    # Binance limits now govern ALODBE's own Binance paper worker (central risk).
    response = client.put("/api/risk/limits/binance_futures", json={"max_leverage": "2"})
    assert response.status_code == 200
    response = client.put("/api/risk/limits/binance_futures", json={"max_leverage": "6"})
    assert response.status_code == 422
    r = client.put("/api/risk/limits/bist", json={"allow_short": True})
    assert r.status_code == 422
    r = client.put("/api/risk/limits/nasdaq", json={"max_order_notional": "200"})
    assert r.status_code == 200 and r.json()["max_order_notional"] == "200"
    assert client.post("/api/risk/kill-switch", json={"active": True}).json() == {
        "kill_switch_active": True
    }


def test_paper_flow(client, services, clock):
    r = client.post(
        "/api/paper/accounts",
        json={"name": "demo", "market_id": "xetra", "initial_cash": "10000", "fee_bps": "5"},
    )
    assert r.status_code == 201
    acc = r.json()
    assert acc["currency"] == "EUR" and acc["equity"] == "10000"
    order = {
        "symbol": "SAP",
        "side": "buy",
        "quantity": "2",
        "price": "200",
        "price_source": "manual-entry",
    }
    endpoint = f"/api/paper/accounts/{acc['id']}/orders"
    r = client.post(endpoint, json=order)
    assert r.status_code == 503
    assert r.json()["detail"] == "execution_quote_source_not_configured"
    assert client.get(endpoint).json() == []

    class FixtureProvider:
        source_id = "fixture-market"

        def quote(self, symbol, side):
            return ExecutionQuote(
                "xetra",
                symbol,
                side,
                Decimal("200"),
                Decimal("10"),
                clock.now(),
                self.source_id,
            )

    services.quotes.register("xetra", FixtureProvider())
    r = client.post(endpoint, json=order)
    assert r.status_code == 409
    assert r.json()["detail"] == "expected_price_source_mismatch"
    order["price_source"] = "fixture-market"
    order["price"] = "199"
    r = client.post(endpoint, json=order)
    assert r.status_code == 409
    assert r.json()["detail"] == "expected_price_mismatch"
    assert client.get(endpoint).json() == []
    del order["price"]
    del order["price_source"]
    r = client.post(endpoint, json=order)
    assert r.status_code == 201 and r.json()["status"] == "filled"
    pos = client.get(f"/api/paper/accounts/{acc['id']}/positions").json()
    assert pos[0]["symbol"] == "SAP" and pos[0]["quantity"] == "2"
    orders = client.get(f"/api/paper/accounts/{acc['id']}/orders").json()
    assert orders[0]["price_source"] == "fixture-market"
    assert orders[0]["fill_price"] == "200"
    assert client.get("/api/paper/accounts/999").status_code == 404
    bad = client.post(
        "/api/paper/accounts", json={"name": "x", "market_id": "xetra", "initial_cash": "0"}
    )
    assert bad.status_code == 422


def test_ai_endpoints(client):
    integrations = client.get("/api/ai/integrations").json()
    assert len(integrations) == 8
    assert any(item["id"] == "xgboost" and item["adapter_implemented"] for item in integrations)
    ready_ids = {i["id"] for i in integrations if i["status"] == "ready"}
    assert ready_ids <= {
        "lightgbm",
        "xgboost",
        "river",
        "qlib",
        "pytorch",
        "rl",
        "vectorbt",
        "nautilus",
    }
    assert all(i["id"] != "freqai" for i in integrations)
    m = client.post("/api/ai/models", json={"name": "x", "integration": "vectorbt"}).json()
    r = client.post(
        f"/api/ai/models/{m['id']}/train",
        json={"adapter_id": "csv", "symbol": "A", "timeframe": "1d"},
    )
    assert r.status_code == 409
    assert (
        client.post("/api/ai/models", json={"name": "x", "integration": "nope"}).status_code == 404
    )
    assert client.get("/api/ai/jobs").json() == []
    assert client.get("/api/ai/jobs/999/artifact").status_code == 404


def test_data_sources(client):
    src = client.get("/api/data/sources").json()
    assert src[0]["id"] == "csv" and src[0]["is_free"] is True


def test_serves_built_frontend_and_keeps_api_404(settings, clock, tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>ALODBE</title>")
    (dist / "manifest.webmanifest").write_text("{}")
    from dataclasses import replace

    s = replace(settings, frontend_dist=dist)
    svc = build_services(s, clock=clock)
    headers = {"Authorization": f"Bearer {s.access_token}"}
    with TestClient(create_app(services=svc), headers=headers) as c:
        assert "ALODBE" in c.get("/").text
        assert "ALODBE" in c.get("/paper").text  # SPA fallback
        assert c.get("/manifest.webmanifest").text == "{}"
        assert c.get("/api/unknown").status_code == 404
