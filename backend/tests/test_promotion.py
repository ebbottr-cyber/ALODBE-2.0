"""Model promotion: measurable gate + operator confirmation, history and rollback."""

import pytest

from alodbe.ai.contracts import (
    AIIntegration,
    Capability,
    IntegrationDescriptor,
    TrainingResult,
)
from alodbe.ai.promotion import binomial_p_value
from alodbe.ai.registry import IntegrationRegistry
from alodbe.services import build_services


class _ScoredIntegration(AIIntegration):
    """Test-only: returns the held-out scores given in params (no market data invented)."""

    descriptor = IntegrationDescriptor(
        id="test-scored",
        name="Test scored",
        role="test",
        python_modules=("json",),
        install_hint="",
        capabilities=(Capability.TRAIN,),
        license="n/a",
    )
    adapter_implemented = True

    def train(self, params, dataset):
        test = {"rows": params["rows"], "accuracy": params["acc"], "majority_accuracy": 0.5}
        return TrainingResult(
            metrics={"baseline_gate": params["gate"], "test": test},
            research_artifact={"format": "lightgbm_native_text_v1", "model": "fixture"},
        )


@pytest.fixture
def svc(settings, clock):
    root = settings.data_dir / "csv" / "nasdaq"
    root.mkdir(parents=True)
    (root / "ABC_1d.csv").write_text(
        "open_time,open,high,low,close,volume\n2026-01-01T00:00:00Z,1,1,1,1,1\n"
    )
    services = build_services(
        settings, clock=clock, integrations=IntegrationRegistry([_ScoredIntegration()])
    )
    yield services
    services.close()


def _trained(svc, name, **params):
    model = svc.models.register(name, "test-scored", "nasdaq", params)
    job = svc.training.submit(
        model["id"],
        {"adapter_id": "csv_nasdaq", "symbol": "ABC", "timeframe": "1d"},
        run_inline=True,
    )
    assert job["status"] == "succeeded", job["error"]
    return svc.models.get(model["id"])


def _promote(client, model, phrase=None, note="validated on held-out test"):
    phrase = phrase or f"PROMOTE {model['name']} v{model['version']}"
    return client.post(
        f"/api/ai/models/{model['id']}/promote", json={"confirmation": phrase, "note": note}
    )


def test_binomial_gate_values():
    assert binomial_p_value(100, 0.75, 0.5) < 1e-5
    assert binomial_p_value(50, 0.55, 0.5) > 0.2
    assert binomial_p_value(10, 1.0, 0.0) == 1.0


def test_weak_or_failed_models_cannot_be_promoted(svc, client):
    weak = _trained(svc, "weak", rows=50, acc=0.55, gate="PASS")
    gate = client.get(f"/api/ai/models/{weak['id']}/promotion-gate").json()
    assert gate["passed"] is False and gate["checks"]["test_edge_significant"] is False
    assert gate["required_confirmation"] == "PROMOTE weak v1"
    assert _promote(client, weak).status_code == 409
    failed_gate = _trained(svc, "nogate", rows=100, acc=0.75, gate="FAIL")
    assert _promote(client, failed_gate).json()["detail"] == "promotion_gate_failed"
    assert svc.promotions.champion("nasdaq") is None


def test_operator_promotion_history_and_rollback(svc, client):
    a = _trained(svc, "alpha", rows=100, acc=0.75, gate="PASS")
    assert _promote(client, a, phrase="yes").status_code == 403
    assert _promote(client, a, note=" ").json()["detail"] == "operator_note_required"
    response = _promote(client, a)
    assert response.status_code == 200, response.text
    assert response.json()["model_id"] == a["id"]
    assert response.json()["execution_authorized"] is False

    # Training a better model changes nothing until an operator promotes it.
    b = _trained(svc, "beta", rows=120, acc=0.8, gate="PASS")
    assert svc.promotions.champion("nasdaq")["model_id"] == a["id"]
    assert _promote(client, b).status_code == 200
    assert svc.promotions.champion("nasdaq")["model_id"] == b["id"]
    assert svc.models.get(a["id"])["status"] == "trained"  # old model kept intact

    bad = client.post(
        "/api/ai/markets/nasdaq/rollback", json={"confirmation": "ROLLBACK nyse", "note": "x"}
    )
    assert bad.status_code == 403
    rolled = client.post(
        "/api/ai/markets/nasdaq/rollback",
        json={"confirmation": "ROLLBACK nasdaq", "note": "beta underperformed in paper"},
    )
    assert rolled.status_code == 200
    assert rolled.json()["champion"]["model_id"] == a["id"]
    assert rolled.json()["champion"]["action"] == "rollback_restore"
    history = client.get("/api/ai/promotions", params={"market_id": "nasdaq"}).json()
    assert [h["model_id"] for h in history] == [a["id"], b["id"], a["id"]]
    assert [h["retired_reason"] for h in history] == [None, "rolled_back", "superseded"]
    markets = {m["id"]: m for m in client.get("/api/dashboard").json()["markets"]}
    assert markets["nasdaq"]["promoted_ai_model"]["model_id"] == a["id"]
    assert markets["nasdaq"]["auto_paper"] == "BLOCKED"
    with svc.db.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM paper_orders").fetchone()[0] == 0
