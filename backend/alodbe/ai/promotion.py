"""Operator-approved research-champion promotion with history and rollback.

Training never changes which model is a market's champion. Promotion needs a
measurable gate (baseline gate, verified artifact, and a one-sided exact binomial
test of held-out test accuracy against the majority baseline) *and* an explicit
operator confirmation. A champion is research status only: it authorizes no orders.
"""

from __future__ import annotations

import json
import math
from typing import Any

from alodbe.ai.registry import ModelRegistry, TrainingService
from alodbe.core.clock import Clock, utc_iso
from alodbe.core.db import Database

MAX_P_VALUE = 0.05
MIN_TEST_ROWS = 40


def binomial_p_value(rows: int, accuracy: float, baseline: float) -> float:
    """P(X >= correct) for X ~ Binomial(rows, baseline): chance the edge is luck.

    Numerically stable for any ``rows``: terms are summed in log space
    (``lgamma`` + log-sum-exp), so no ``comb * p**k`` float overflow or underflow.

    Caveat (documented, not hidden): the test assumes independent rows. Daily
    time-series predictions are serially dependent, so this p-value is optimistic;
    it is one gate among several (walk-forward split, baseline gate, operator review).
    """
    if rows <= 0 or not math.isfinite(accuracy) or not 0 < baseline < 1:
        return 1.0
    correct = max(0, min(rows, round(accuracy * rows)))
    if correct == 0:
        return 1.0
    log_p, log_q = math.log(baseline), math.log1p(-baseline)
    log_n = math.lgamma(rows + 1)
    terms = [
        log_n - math.lgamma(k + 1) - math.lgamma(rows - k + 1) + k * log_p + (rows - k) * log_q
        for k in range(correct, rows + 1)
    ]
    peak = max(terms)
    total = peak + math.log(sum(math.exp(t - peak) for t in terms))
    return min(1.0, math.exp(total)) if total > -745 else 0.0


class PromotionService:
    def __init__(
        self, db: Database, models: ModelRegistry, training: TrainingService, clock: Clock
    ) -> None:
        self._db = db
        self._models = models
        self._training = training
        self._clock = clock

    def gate(self, model_id: int) -> dict[str, Any]:
        """Measured promotion checks; ``passed`` is True only if every check passes."""
        model = self._models.get(model_id)
        checks: dict[str, Any] = {"model_trained": model["status"] == "trained"}
        jobs = [j for j in self._training.list_jobs(model_id) if j["status"] == "succeeded"]
        job = jobs[0] if jobs else None
        metrics = (job or {}).get("metrics") or {}
        checks["market_assigned"] = model["market_id"] is not None
        checks["baseline_gate_pass"] = metrics.get("baseline_gate") == "PASS"
        checks["economic_gate_pass"] = metrics.get("economic_gate") == "PASS"
        try:
            checks["artifact_integrity_verified"] = bool(
                job and self._training.artifact_metadata(job["id"])["integrity_verified"]
            )
        except KeyError:
            checks["artifact_integrity_verified"] = False
        test = metrics.get("test") if isinstance(metrics.get("test"), dict) else None
        if test and {"rows", "accuracy", "majority_accuracy"} <= test.keys():
            p_value = binomial_p_value(test["rows"], test["accuracy"], test["majority_accuracy"])
            checks["test_rows_sufficient"] = test["rows"] >= MIN_TEST_ROWS
            checks["test_edge_significant"] = p_value < MAX_P_VALUE
            checks["test_p_value"] = round(p_value, 6)
        else:
            checks["test_rows_sufficient"] = False
            checks["test_edge_significant"] = False
            checks["test_p_value"] = None
        passed = all(v for k, v in checks.items() if k != "test_p_value")
        return {
            "model_id": model_id,
            "job_id": job["id"] if job else None,
            "checks": checks,
            "max_p_value": MAX_P_VALUE,
            "passed": passed,
            "execution_authorized": False,
        }

    @staticmethod
    def promotion_phrase(model: dict) -> str:
        return f"PROMOTE {model['name']} v{model['version']}"

    def promote(self, model_id: int, confirmation: str, note: str) -> dict[str, Any]:
        model = self._models.get(model_id)
        if confirmation != self.promotion_phrase(model):
            raise PermissionError("operator_confirmation_required")
        if not note.strip():
            raise ValueError("operator_note_required")
        gate = self.gate(model_id)
        if not gate["passed"]:
            raise ValueError("promotion_gate_failed")
        artifact = self._training.artifact_metadata(gate["job_id"])
        now = utc_iso(self._clock.now())
        with self._db.transaction() as conn:
            current = self._active(conn, model["market_id"])
            if current is not None and current["model_id"] == model_id:
                raise ValueError("model_already_champion")
            if current is not None:
                conn.execute(
                    "UPDATE ai_model_promotions SET retired_at=?, retired_reason=? WHERE id=?",
                    (now, "superseded", current["id"]),
                )
            conn.execute(
                "INSERT INTO ai_model_promotions(market_id,model_id,job_id,gate,operator_note,"
                "action,promoted_at,previous_promotion_id,artifact_sha256) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    model["market_id"],
                    model_id,
                    gate["job_id"],
                    json.dumps(gate),
                    note.strip(),
                    "promote",
                    now,
                    current["id"] if current is not None else None,
                    artifact["sha256"],
                ),
            )
        return self.champion(model["market_id"])

    def _verify_restorable(self, row) -> str | None:
        """Re-check a previous champion before it is restored; None = OK."""
        try:
            model = self._models.get(row["model_id"])
        except KeyError:
            return "rollback_target_model_missing"
        if model["status"] != "trained":
            return "rollback_target_not_trained"
        try:
            meta = self._training.artifact_metadata(row["job_id"])
        except KeyError:
            return "rollback_target_artifact_missing"
        if not meta["integrity_verified"]:
            return "rollback_target_artifact_integrity_failed"
        if row["artifact_sha256"] is not None and meta["sha256"] != row["artifact_sha256"]:
            return "rollback_target_artifact_changed"
        if not self.gate(row["model_id"])["passed"]:
            return "rollback_target_evidence_insufficient"
        return None

    def rollback(self, market_id: str, confirmation: str, note: str) -> dict[str, Any] | None:
        """Retire the champion and restore the champion it explicitly replaced.

        The chain is stored (``previous_promotion_id``), so A -> B -> C followed by two
        rollbacks restores B, then A. The restored model and its artifact are
        re-verified first; a failed check aborts the rollback with no change.
        """
        if confirmation != f"ROLLBACK {market_id}":
            raise PermissionError("operator_confirmation_required")
        if not note.strip():
            raise ValueError("operator_note_required")
        now = utc_iso(self._clock.now())
        with self._db.transaction() as conn:
            current = self._active(conn, market_id)
            if current is None:
                raise ValueError("no_champion_to_roll_back")
            previous = None
            if current["previous_promotion_id"] is not None:
                previous = conn.execute(
                    "SELECT * FROM ai_model_promotions WHERE id=? AND market_id=?",
                    (current["previous_promotion_id"], market_id),
                ).fetchone()
            if previous is not None:
                problem = self._verify_restorable(previous)
                if problem:
                    raise ValueError(problem)
            conn.execute(
                "UPDATE ai_model_promotions SET retired_at=?, retired_reason=? WHERE id=?",
                (now, "rolled_back", current["id"]),
            )
            if previous is not None:
                conn.execute(
                    "INSERT INTO ai_model_promotions(market_id,model_id,job_id,gate,"
                    "operator_note,action,promoted_at,previous_promotion_id,artifact_sha256) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        market_id,
                        previous["model_id"],
                        previous["job_id"],
                        previous["gate"],
                        note.strip(),
                        "rollback_restore",
                        now,
                        # The restored champion's own predecessor: the next rollback.
                        previous["previous_promotion_id"],
                        previous["artifact_sha256"],
                    ),
                )
        return self.champion(market_id)

    @staticmethod
    def _active(conn, market_id: str | None):
        return conn.execute(
            "SELECT * FROM ai_model_promotions WHERE market_id IS ? AND retired_at IS NULL",
            (market_id,),
        ).fetchone()

    def champion(self, market_id: str | None) -> dict[str, Any] | None:
        with self._db.connection() as conn:
            row = self._active(conn, market_id)
        return self._row(row) if row is not None else None

    def history(self, market_id: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM ai_model_promotions"
        args: tuple = ()
        if market_id is not None:
            sql += " WHERE market_id=?"
            args = (market_id,)
        with self._db.connection() as conn:
            rows = conn.execute(sql + " ORDER BY id DESC", args).fetchall()
        return [self._row(r) for r in rows]

    @staticmethod
    def _row(row) -> dict[str, Any]:
        out = dict(row)
        out["gate"] = json.loads(out["gate"])
        out["execution_authorized"] = False
        return out


__all__ = ["PromotionService", "binomial_p_value"]
