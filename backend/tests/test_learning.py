"""V2.0.022 learning analysis: statistics need samples; requests are advice only."""

import sqlite3
from datetime import timedelta

import pytest

from alodbe.auto import learning


def _feedback(services, n, *, net, score, model_id=None):
    # Raw connection (foreign keys off): only the feedback rows matter here.
    conn = sqlite3.connect(services.db.path)
    with conn:
        for i in range(n):
            value = net(i)
            conn.execute(
                "INSERT INTO academy_feedback(trade_id,market_id,account_id,strategy_id,"
                "model_id,symbol,direction,gross_pnl,fees,funding,net_pnl,return_pct,"
                "holding_seconds,exit_reason,regime,signal_correct,fixture,recorded_at,"
                "signal_score) VALUES(?,'nasdaq',1,'S1',?,'AAPL','long',?,'0','0',?,?,60,"
                "'STOP_LOSS','range',?,0,'x',?)",
                (
                    i + 1,
                    model_id,
                    str(value),
                    str(value),
                    str(value),
                    int(value > 0),
                    str(score(i)),
                ),
            )
    conn.close()


def test_small_samples_never_produce_a_verdict(services):
    _feedback(services, 10, net=lambda i: -1, score=lambda i: 0.1)
    report = learning.analysis(services.db, "nasdaq")
    assert report["strategies"]["nasdaq:S1"]["status"] == "INSUFFICIENT_DATA"
    assert learning.refresh_queue(services.db, services.clock) == []
    assert report["automatic_model_change"] is False


def test_significant_negative_expectancy_queues_quarantine_once(services, clock):
    _feedback(services, 40, net=lambda i: -1 if i % 4 else 0.5, score=lambda i: i / 40)
    report = learning.analysis(services.db, "nasdaq")
    verdict = report["strategies"]["nasdaq:S1"]
    assert verdict["status"] == "QUARANTINE_RECOMMENDED"
    assert verdict["p_mean_return_below_zero"] < 0.05
    assert verdict["feature_drift"] is True  # signal scores shifted between halves
    assert report["winners"]["trades"] == 10 and report["losers"]["trades"] == 30
    first = learning.refresh_queue(services.db, clock)
    assert len(first) == 1 and first[0]["action"] == "quarantine"
    assert learning.refresh_queue(services.db, clock) == first  # idempotent
    clock.set(clock.now() + timedelta(minutes=1))
    with pytest.raises(ValueError, match="operator_note_required"):
        learning.resolve(services.db, clock, first[0]["id"], "dismissed", " ")
    done = learning.resolve(services.db, clock, first[0]["id"], "acknowledged", "reviewed")
    assert done["status"] == "acknowledged"
    # Models and the champion were not touched.
    with services.db.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM ai_model_promotions").fetchone()[0] == 0


def test_win_rate_decline_is_degraded_not_quarantined(services):
    _feedback(services, 40, net=lambda i: 2 if i < 20 or i % 3 == 0 else -0.5, score=lambda i: 0.2)
    verdict = learning.analysis(services.db, "nasdaq")["strategies"]["nasdaq:S1"]
    assert verdict["status"] == "DEGRADED" and verdict["p_win_rate_declined"] < 0.05


def test_statistics_helpers():
    assert learning.two_proportion_p(15, 20, 15, 20) == pytest.approx(0.5)
    assert learning.mean_below_zero_p([1.0] * 30) == 1.0
    assert learning.psi([float(i) for i in range(50)], [float(i) for i in range(50)]) == 0
    assert learning.psi([1.0] * 5, [1.0] * 5) is None


def test_learning_api(client):
    body = client.get("/api/academy/learning?market_id=nasdaq").json()
    assert body["closed_trades"] == 0 and body["online_learning"]["status"] == "NOT_CONNECTED"
    assert client.post("/api/academy/requests/refresh").json() == []
    bad = client.post("/api/academy/requests/9", json={"status": "acknowledged", "note": "x"})
    assert bad.status_code == 409
