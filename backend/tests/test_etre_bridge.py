import json
from dataclasses import replace

from fastapi.testclient import TestClient

from alodbe.main import create_app
from alodbe.markets.etre_bridge import STRATEGY, UPSTREAM_COMMIT, read_etre_status
from alodbe.services import build_services


def worker_report(clock):
    return {
        "state": "RUNNING",
        "updated_at": clock.now().timestamp(),
        "real_orders_allowed": False,
        "markets": [
            {
                "market": "BINANCE_USDM",
                "strategy": STRATEGY,
                "upstream_commit": UPSTREAM_COMMIT,
                "mode": "PAPER",
                "real_orders_allowed": False,
                "entry_enabled": True,
                "killed": False,
                "last_cycle": clock.now().timestamp(),
                "blocks": [],
                "summary": {
                    "id": "etre_binance_usdm",
                    "currency": "USDT",
                    "equity": 10000,
                    "realized_pnl": 0,
                    "unrealized_pnl": None,
                },
            },
            {"market": "HYPERLIQUID_USDC", "summary": {"equity": 999}},
        ],
    }


def test_etre_bridge_disabled_by_default(client):
    report = client.get("/api/markets/binance_futures/etre").json()
    assert report["status"] == "not_configured"
    assert report["summary"] is None
    assert report["central_risk_linked"] is False
    assert report["real_orders_allowed"] is False


def test_read_only_binance_report_preserves_unknowns(tmp_path, clock):
    path = tmp_path / "status.json"
    original = json.dumps(worker_report(clock))
    path.write_text(original, encoding="utf-8")
    report = read_etre_status(path, clock.now())
    assert report["status"] == "fresh_report"
    assert report["entry_enabled_reported"] is True
    assert report["cycle_fresh"] is True
    assert report["entry_ready_reported"] is True
    assert report["worker_identity_verified"] is False
    assert report["central_risk_linked"] is False
    assert report["summary"]["equity"] == 10000
    assert report["summary"]["unrealized_pnl"] is None
    assert "HYPERLIQUID" not in json.dumps(report)
    assert path.read_text(encoding="utf-8") == original


def test_stale_or_unexpected_report_is_rejected(tmp_path, clock):
    path = tmp_path / "status.json"
    payload = worker_report(clock)
    payload["updated_at"] -= 21
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert read_etre_status(path, clock.now())["status"] == "stale"
    payload["updated_at"] = clock.now().timestamp()
    payload["markets"][0]["real_orders_allowed"] = True
    path.write_text(json.dumps(payload), encoding="utf-8")
    report = read_etre_status(path, clock.now())
    assert report["status"] == "unavailable_or_invalid"
    assert report["summary"] is None


def test_authenticated_etre_route_never_starts_worker(settings, clock, tmp_path):
    path = tmp_path / "status.json"
    path.write_text(json.dumps(worker_report(clock)), encoding="utf-8")
    cfg = replace(settings, etre_status_file=path)
    svc = build_services(cfg, clock=clock)
    headers = {"Authorization": f"Bearer {cfg.access_token}"}
    with TestClient(create_app(services=svc), headers=headers) as client:
        report = client.get("/api/markets/binance_futures/etre").json()
        assert report["status"] == "fresh_report"
        assert report["execution_managed_externally"] is True
        account = client.post(
            "/api/paper/accounts",
            json={"name": "test", "market_id": "binance_futures", "initial_cash": "1000"},
        ).json()
        response = client.post(
            f"/api/paper/accounts/{account['id']}/orders",
            json={"symbol": "BTCUSDT", "side": "buy", "quantity": "0.01"},
        )
        assert response.status_code == 503
        assert response.json()["detail"] == "binance_execution_managed_by_etre"
        assert svc.ledger.orders(account["id"]) == []
        assert not svc.quotes.is_configured("binance_futures")


def test_fresh_heartbeat_does_not_prove_fresh_scan(tmp_path, clock):
    path = tmp_path / "status.json"
    payload = worker_report(clock)
    payload["markets"][0]["last_cycle"] -= 91
    path.write_text(json.dumps(payload), encoding="utf-8")
    report = read_etre_status(path, clock.now())
    assert report["status"] == "fresh_report"
    assert report["entry_enabled_reported"] is True
    assert report["cycle_fresh"] is False
    assert report["entry_ready_reported"] is False

    payload["markets"][0]["last_cycle"] = clock.now().timestamp()
    payload["markets"][0]["blocks"] = ["fixture_data_unavailable"]
    path.write_text(json.dumps(payload), encoding="utf-8")
    report = read_etre_status(path, clock.now())
    assert report["cycle_fresh"] is True
    assert report["blocked_reported"] is True
    assert report["entry_ready_reported"] is False
