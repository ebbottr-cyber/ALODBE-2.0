"""V2.0.022 continuous learning: analysis of closed paper trades, advice only.

Everything here is computed from ``academy_feedback`` rows (fixture rows excluded).
Nothing trains, promotes, switches or quarantines a model by itself: the output is
evidence plus a persisted *request* that an operator acts on. A single trade never
changes anything; every test needs a minimum sample and a significance level.
"""

from __future__ import annotations

import json
import math
from decimal import Decimal
from typing import Any

from alodbe.core.clock import Clock, utc_iso
from alodbe.core.db import Database

MIN_GROUP = 30  # minimum closed trades for any model/strategy verdict
MIN_DRIFT_SIDE = 20  # minimum trades on each side of a drift comparison
ALPHA = 0.05
PSI_BINS = 5
PSI_ALERT = 0.25  # conventional "significant shift" level


def _f(value: Any) -> float | None:
    return None if value is None else float(value)


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 6) if values else None


def _normal_sf(z: float) -> float:
    return 0.5 * math.erfc(z / math.sqrt(2))


def two_proportion_p(wins_a: int, n_a: int, wins_b: int, n_b: int) -> float:
    """One-sided p-value that proportion b is lower than proportion a."""
    if n_a == 0 or n_b == 0:
        return 1.0
    pooled = (wins_a + wins_b) / (n_a + n_b)
    se = math.sqrt(pooled * (1 - pooled) * (1 / n_a + 1 / n_b))
    if se == 0:
        return 1.0
    return _normal_sf((wins_a / n_a - wins_b / n_b) / se)


def mean_below_zero_p(values: list[float]) -> float:
    """One-sided p-value that the mean is below zero (normal approximation)."""
    n = len(values)
    if n < 2:
        return 1.0
    mean = sum(values) / n
    sd = math.sqrt(sum((v - mean) ** 2 for v in values) / (n - 1))
    if sd == 0:
        return 0.0 if mean < 0 else 1.0
    return _normal_sf(-mean / (sd / math.sqrt(n)))


def psi(expected: list[float], actual: list[float], bins: int = PSI_BINS) -> float | None:
    """Population stability index of ``actual`` against quantile bins of ``expected``."""
    if len(expected) < MIN_DRIFT_SIDE or len(actual) < MIN_DRIFT_SIDE:
        return None
    ordered = sorted(expected)
    edges = [ordered[int(len(ordered) * i / bins)] for i in range(1, bins)]

    def shares(values: list[float]) -> list[float]:
        counts = [0] * bins
        for v in values:
            counts[sum(v > e for e in edges)] += 1
        return [max(c / len(values), 1e-4) for c in counts]

    e, a = shares(expected), shares(actual)
    return round(sum((ai - ei) * math.log(ai / ei) for ai, ei in zip(a, e, strict=True)), 4)


def _side(rows: list[dict]) -> dict[str, Any]:
    exits: dict[str, int] = {}
    for r in rows:
        exits[r["exit_reason"]] = exits.get(r["exit_reason"], 0) + 1
    return {
        "trades": len(rows),
        "avg_return_pct": _mean([float(r["return_pct"]) for r in rows]),
        "avg_holding_seconds": _mean([float(r["holding_seconds"]) for r in rows]),
        "avg_mfe_pct": _mean([v for r in rows if (v := _f(r.get("mfe_pct"))) is not None]),
        "avg_mae_pct": _mean([v for r in rows if (v := _f(r.get("mae_pct"))) is not None]),
        "avg_signal_score": _mean(
            [v for r in rows if (v := _f(r.get("signal_score"))) is not None]
        ),
        "exit_reasons": dict(sorted(exits.items())),
    }


def _faulty_signals(rows: list[dict]) -> dict[str, Any]:
    """Where the entry signal was wrong (price moved against it before costs)."""
    out: dict[str, Any] = {}
    for key in ("regime", "strategy_id"):
        groups: dict[str, list[int]] = {}
        for r in rows:
            groups.setdefault(str(r[key]), []).append(int(r["signal_correct"]))
        out[f"by_{key}"] = {
            k: {"trades": len(v), "wrong_signal_rate": round(1 - sum(v) / len(v), 4)}
            for k, v in sorted(groups.items())
        }
    return out


def _verdict(rows: list[dict]) -> dict[str, Any]:
    """Degradation verdict for one model or strategy, with its statistical evidence."""
    n = len(rows)
    if n < MIN_GROUP:
        return {"status": "INSUFFICIENT_DATA", "trades": n, "min_trades": MIN_GROUP}
    rets = [float(r["return_pct"]) for r in rows]
    p_negative = mean_below_zero_p(rets)
    half = n // 2
    early, late = rows[:half], rows[half:]
    p_decline = two_proportion_p(
        sum(int(Decimal(r["net_pnl"]) > 0) for r in early),
        len(early),
        sum(int(Decimal(r["net_pnl"]) > 0) for r in late),
        len(late),
    )
    scores_e = [v for r in early if (v := _f(r.get("signal_score"))) is not None]
    scores_l = [v for r in late if (v := _f(r.get("signal_score"))) is not None]
    feature_psi = psi(scores_e, scores_l)
    if p_negative < ALPHA:
        status = "QUARANTINE_RECOMMENDED"  # significantly negative after costs
    elif p_decline < ALPHA:
        status = "DEGRADED"
    else:
        status = "STABLE"
    return {
        "status": status,
        "trades": n,
        "p_mean_return_below_zero": round(p_negative, 6),
        "p_win_rate_declined": round(p_decline, 6),
        "signal_score_psi": feature_psi,
        "feature_drift": None if feature_psi is None else feature_psi >= PSI_ALERT,
        "alpha": ALPHA,
    }


def _rows(db: Database, market_id: str | None) -> list[dict]:
    sql = (
        "SELECT * FROM academy_feedback WHERE fixture=0 "
        "AND (execution_mode IS NULL OR execution_mode IN ('LIVE_PAPER','LIVE_QUOTE_PAPER'))"
    )
    args: list[Any] = []
    if market_id is not None:
        sql += " AND market_id=?"
        args.append(market_id)
    with db.connection() as conn:
        return [dict(r) for r in conn.execute(sql + " ORDER BY id", args)]


def analysis(db: Database, market_id: str | None = None) -> dict[str, Any]:
    rows = _rows(db, market_id)
    winners = [r for r in rows if Decimal(r["net_pnl"]) > 0]
    losers = [r for r in rows if Decimal(r["net_pnl"]) <= 0]
    groups: dict[str, dict[str, list[dict]]] = {"strategy": {}, "model": {}}
    for r in rows:
        groups["strategy"].setdefault(f"{r['market_id']}:{r['strategy_id']}", []).append(r)
        if r["model_id"] is not None:
            groups["model"].setdefault(f"{r['market_id']}:{r['model_id']}", []).append(r)
    return {
        "market_id": market_id,
        "closed_trades": len(rows),
        "winners": _side(winners),
        "losers": _side(losers),
        "faulty_signals": _faulty_signals(rows),
        "strategies": {k: _verdict(v) for k, v in sorted(groups["strategy"].items())},
        "models": {k: _verdict(v) for k, v in sorted(groups["model"].items())},
        "online_learning": {
            "status": "NOT_CONNECTED",
            "reason": "no_live_model_inference_so_no_per_trade_feature_vectors",
            "applies_to": "candidate_models_only",
        },
        "automatic_model_change": False,
    }


def refresh_queue(db: Database, clock: Clock, market_id: str | None = None) -> list[dict]:
    """Persist one open request per degraded/negative subject; idempotent."""
    report = analysis(db, market_id)
    now = utc_iso(clock.now())
    with db.transaction() as conn:
        for kind in ("strategies", "models"):
            for subject, verdict in report[kind].items():
                if verdict["status"] not in ("DEGRADED", "QUARANTINE_RECOMMENDED"):
                    continue
                market, ref = subject.split(":", 1)
                action = (
                    "quarantine" if verdict["status"] == "QUARANTINE_RECOMMENDED" else "retrain"
                )
                conn.execute(
                    "INSERT OR IGNORE INTO academy_requests(market_id,subject_kind,subject,"
                    "action,evidence,status,created_at) VALUES(?,?,?,?,?,'open',?)",
                    (
                        market,
                        kind[:-1] if kind == "models" else "strategy",
                        ref,
                        action,
                        json.dumps(verdict, sort_keys=True),
                        now,
                    ),
                )
    return requests(db, market_id)


def requests(db: Database, market_id: str | None = None) -> list[dict]:
    sql = "SELECT * FROM academy_requests"
    args: list[Any] = []
    if market_id is not None:
        sql += " WHERE market_id=?"
        args.append(market_id)
    with db.connection() as conn:
        out = [dict(r) for r in conn.execute(sql + " ORDER BY id DESC LIMIT 200", args)]
    for r in out:
        r["evidence"] = json.loads(r["evidence"])
    return out


def resolve(db: Database, clock: Clock, request_id: int, status: str, note: str) -> dict:
    if status not in ("acknowledged", "dismissed"):
        raise ValueError("invalid_request_status")
    if not note.strip():
        raise ValueError("operator_note_required")
    with db.transaction() as conn:
        cur = conn.execute(
            "UPDATE academy_requests SET status=?,note=?,resolved_at=? "
            "WHERE id=? AND status='open'",
            (status, note.strip()[:500], utc_iso(clock.now()), request_id),
        )
        if cur.rowcount != 1:
            raise ValueError("request_not_open")
        row = conn.execute("SELECT * FROM academy_requests WHERE id=?", (request_id,)).fetchone()
    return {**dict(row), "evidence": json.loads(row["evidence"])}
