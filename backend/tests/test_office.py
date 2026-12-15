from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from alodbe.main import create_app
from alodbe.office.bridge import LocalOfficeHealthBridge, OfficeConnectionState

# Test-only synthetic health response; never treated as a live office report.
HEALTH = {"ok": True, "version": "1.0.0", "db": "wal", "llm": "AI_CONNECTED"}


def test_health_probe_is_cached_and_never_claims_verified_agents(clock):
    now = 100.0
    calls = []
    reply = HEALTH

    def fetch(port, ca):
        calls.append((port, ca))
        return reply

    bridge = LocalOfficeHealthBridge(8444, Path("fixture-ca.pem"), clock, fetch, lambda: now)
    assert bridge.state() is OfficeConnectionState.NOT_CONNECTED
    assert calls == []
    first = bridge.status(refresh=True)
    assert first["state"] == "health_reachable"
    assert first["agent_status_verified"] is False
    assert first["decision_exchange_enabled"] is False
    assert first["execution_authorized"] is False
    assert bridge.receive_proposals() == []
    assert bridge.status(refresh=True) == first
    assert len(calls) == 1
    now += 31
    assert bridge.state() is OfficeConnectionState.NOT_CONNECTED
    assert bridge.status()["reason"] == "PROBE_STALE"
    reply = {**HEALTH, "llm": "AI_OFFLINE", "private": "must_not_escape"}
    degraded = bridge.status(refresh=True)
    assert degraded["state"] == "health_degraded"
    assert "private" not in degraded["health"]
    now += 15
    reply = {"status": "ok", "version": "2.0.1"}
    failed = bridge.status(refresh=True)
    assert failed["state"] == "not_connected"
    assert failed["health"] is None


def test_probe_transport_failure_does_not_authorize_anything(clock):
    def fail(port, ca):
        raise OSError("fixture TLS failure")

    bridge = LocalOfficeHealthBridge(8444, Path("fixture.pem"), clock, fail)
    result = bridge.status(refresh=True)
    assert result["reason"] == "HEALTH_UNAVAILABLE"
    assert result["state"] == "not_connected"
    assert result["real_orders_allowed"] is False


def test_scoped_office_token_can_read_only_snapshot(settings):
    office_token = "o" * 40
    cfg = replace(settings, office_read_token=office_token)
    app = create_app(settings=cfg)
    services = app.state.services
    services.ledger.create_account(
        services.markets.get("bist"), "private account label", Decimal("10000"), Decimal("10")
    )
    before = services.ledger.list_accounts()
    reader = {"Authorization": "Bearer " + office_token}
    operator = {"Authorization": "Bearer " + settings.access_token}
    with TestClient(app) as client:
        assert client.get("/api/office/snapshot").status_code == 401
        response = client.get("/api/office/snapshot", headers=reader)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        body = response.json()
        assert body["schema"] == "alodbe.office_snapshot.v1"
        assert body["office_execution_authorized"] is False
        assert body["decision_exchange_enabled"] is False
        assert body["office_health"]["state"] == "not_connected"
        assert len(body["markets"]) == 6
        markets = {m["id"]: m for m in body["markets"]}
        assert markets["bist"]["paper_accounts_internal"] == 1
        assert markets["binance_futures"]["internal_risk_limits"] is None
        assert markets["bealod_solana"]["internal_risk_limits"]["max_open_positions"] == 5
        assert "private account label" not in response.text
        assert office_token not in response.text
        for path in (
            "/api/office/status",
            "/api/auth/verify",
            "/api/paper/accounts",
            "/api/ai/jobs",
            "/api/risk",
        ):
            assert client.get(path, headers=reader).status_code == 401
        for path in (
            "/api/office/snapshot",
            "/api/risk/kill-switch",
            "/api/paper/accounts",
            "/api/ai/models",
        ):
            assert client.post(path, headers=reader, json={}).status_code == 401
        duplicate = client.get(
            "/api/office/snapshot",
            headers=[("Authorization", reader["Authorization"]), ("Authorization", "wrong")],
        )
        assert duplicate.status_code == 401
        assert client.get("/api/office/status", headers=operator).status_code == 200
        assert client.get("/api/auth/verify", headers=operator).status_code == 204
    assert not services.risk.kill_switch_active()
    assert before == services.ledger.list_accounts()
    assert office_token not in repr(cfg)


def test_office_settings_reject_unsafe_or_partial_config(settings):
    with pytest.raises(RuntimeError, match="ALODBE_OFFICE_READ_TOKEN"):
        create_app(settings=replace(settings, office_read_token=settings.access_token))
    with pytest.raises(ValueError, match="office_health_requires"):
        create_app(settings=replace(settings, office_health_port=8444))
    with pytest.raises(ValueError, match="must_differ"):
        create_app(
            settings=replace(
                settings, office_health_port=settings.port, office_ca_file=Path("fixture.pem")
            )
        )
