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
            metrics={
                "baseline_gate": params["gate"],
                "economic_gate": params.get("economic_gate", "PASS"),
                "test": test,
            },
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
    economic_fail = _trained(svc, "negative", rows=100, acc=0.75, gate="PASS", economic_gate="FAIL")
    assert not svc.promotions.gate(economic_fail["id"])["checks"]["economic_gate_pass"]
    assert _promote(client, economic_fail).status_code == 409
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


@pytest.mark.parametrize("rows", [40, 100, 2000, 10000])
def test_binomial_is_numerically_stable_for_large_samples(rows):
    """P1 regression: math.comb * p**k overflowed (OverflowError) for large n."""
    edge = binomial_p_value(rows, 0.60, 0.5)
    null = binomial_p_value(rows, 0.50, 0.5)
    assert 0.0 <= edge <= 1.0 and 0.0 <= null <= 1.0
    assert edge < null
    assert 0.4 < null <= 0.6  # P(X >= n/2) under the null is about one half
    if rows >= 2000:
        assert edge < 1e-12  # a 10-point edge on thousands of rows is not luck


def test_binomial_matches_exact_small_case():
    import math

    exact = sum(math.comb(40, k) * 0.5**40 for k in range(28, 41))
    assert binomial_p_value(40, 0.7, 0.5) == pytest.approx(exact, rel=1e-9)


def test_rollback_chain_a_b_c_restores_b_then_a(svc):
    note = "operator verified"
    models = [_trained(svc, n, rows=100, acc=0.75, gate="PASS") for n in ("a", "b", "c")]
    for m in models:
        svc.promotions.promote(m["id"], f"PROMOTE {m['name']} v1", note)
    assert svc.promotions.champion("nasdaq")["model_id"] == models[2]["id"]
    first = svc.promotions.rollback("nasdaq", "ROLLBACK nasdaq", note)
    assert first["model_id"] == models[1]["id"]
    second = svc.promotions.rollback("nasdaq", "ROLLBACK nasdaq", note)
    assert second["model_id"] == models[0]["id"]
    assert svc.promotions.rollback("nasdaq", "ROLLBACK nasdaq", note) is None


def test_rollback_refuses_tampered_artifact(svc):
    note = "operator verified"
    a = _trained(svc, "a", rows=100, acc=0.75, gate="PASS")
    b = _trained(svc, "b", rows=100, acc=0.75, gate="PASS")
    svc.promotions.promote(a["id"], "PROMOTE a v1", note)
    svc.promotions.promote(b["id"], "PROMOTE b v1", note)
    with svc.db.transaction() as conn:
        conn.execute(
            "UPDATE ai_research_artifacts SET payload=payload||' ' WHERE model_id=?", (a["id"],)
        )
    with pytest.raises(ValueError, match="rollback_target_artifact_integrity_failed"):
        svc.promotions.rollback("nasdaq", "ROLLBACK nasdaq", note)
    assert svc.promotions.champion("nasdaq")["model_id"] == b["id"]  # unchanged
