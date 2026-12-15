from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from alodbe.main import create_app


@pytest.mark.parametrize("token", [None, "", "short", " " * 40, "a" * 129])
def test_startup_requires_valid_secret(settings, token):
    with pytest.raises(RuntimeError, match="ALODBE_ACCESS_TOKEN"):
        create_app(settings=replace(settings, access_token=token))


def test_non_loopback_bind_rejected(settings):
    with pytest.raises(RuntimeError, match="ALODBE_HOST must be loopback"):
        create_app(settings=replace(settings, host="0.0.0.0"))


def test_public_liveness_and_protected_routes(settings, services):
    with TestClient(create_app(services=services)) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.headers["cache-control"] == "no-store"
        for path in (
            "/api/health/ready",
            "/api/health/detailed",
            "/api/auth/verify",
            "/api/markets",
            "/api/paper/accounts",
            "/api/ai/models",
            "/api/risk",
            "/api/data/sources",
            "/api",
        ):
            response = client.get(path)
            assert response.status_code == 401
            assert response.headers["www-authenticate"] == "Bearer"
            assert response.headers["cache-control"] == "no-store"
        assert client.post("/api/risk/kill-switch", json={"active": True}).status_code == 401
        assert not services.risk.kill_switch_active()
        assert client.get("/docs").status_code == 404
        assert client.get("/openapi.json").status_code == 404
        wrong = client.get("/api/auth/verify", headers={"Authorization": "Bearer incorrect"})
        assert wrong.status_code == 401
        headers = {"Authorization": f"Bearer {settings.access_token}"}
        assert client.get("/api/auth/verify", headers=headers).status_code == 204
        assert client.get("/api/paper/accounts", headers=headers).status_code == 200
        assert client.get("/api/health/detailed", headers=headers).headers["cache-control"] == (
            "no-store"
        )


def test_token_not_in_settings_repr(settings):
    assert settings.access_token not in repr(settings)
