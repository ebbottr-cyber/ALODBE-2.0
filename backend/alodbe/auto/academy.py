"""Paper results -> AI Academy feedback and performance metrics.

Each auto-paper round trip writes exactly one ``academy_feedback`` row in the same
transaction as its exit fill. Metrics are computed from those rows only; nothing is
estimated or padded. Trades driven by test fixtures carry ``fixture=1`` and are
excluded from reported metrics by default.

Retraining is only *recommended* here; no model is trained, promoted or switched.
"""

from __future__ import annotations

import math
import sqlite3
from datetime import datetime
from decimal import Decimal
from typing import Any

from alodbe.core.db import Database
from alodbe.data.delayed_equity import LIVE_MODE
from alodbe.data.delayed_equity import MODE as DELAYED_MODE

MIN_TRADES_FOR_DRIFT = 40
DRIFT_WINDOW = 20
MIN_TRADES_FOR_RETRAIN_ADVICE = 30


def record_feedback(conn: sqlite3.Connection, trade_id: int, recorded_at: str) -> None:
    """Write the Academy row of a just-closed auto-paper trade (idempotent)."""
    t = conn.execute("SELECT * FROM auto_paper_trades WHERE id=?", (trade_id,)).fetchone()
    if t is None or t["status"] != "closed":
        raise ValueError("academy_feedback_requires_closed_trade")
    entry_cost = Decimal(t["entry_price"]) * Decimal(t["quantity"])
    fees = Decimal(t["entry_fee"]) + Decimal(t["exit_fee"])
    net = Decimal(t["net_pnl"])
    holding = int(
        (
            datetime.fromisoformat(t["closed_at"]) - datetime.fromisoformat(t["opened_at"])
        ).total_seconds()
    )
    gross = Decimal(t["gross_pnl"])
    conn.execute(
        "INSERT OR IGNORE INTO academy_feedback(trade_id,market_id,account_id,strategy_id,"
        "model_id,symbol,direction,gross_pnl,fees,funding,net_pnl,return_pct,holding_seconds,"
        "exit_reason,regime,signal_correct,fixture,recorded_at,entry_reason,signal_score,"
        "model_version,risk_pct,mfe_pct,mae_pct,execution_mode,entry_source,exit_source) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            trade_id,
            t["market_id"],
            t["account_id"],
            t["strategy_id"],
            t["model_id"],
            t["symbol"],
            t["direction"],
            str(gross),
            str(fees),
            t["funding"] or "0",
            str(net),
            str((net / entry_cost * 100).quantize(Decimal("0.0001"))) if entry_cost else "0",
            holding,
            t["exit_reason"],
            t["regime"],
            # The entry signal was right if price moved in its direction (before costs).
            1 if gross > 0 else 0,
            1 if t["entry_reason"].startswith("fixture") or _is_fixture(conn, t) else 0,
            recorded_at,
            t["entry_reason"],
            t["signal_score"],
            t["model_version"],
            t["risk_pct"],
            *_excursion(t, Decimal(t["exit_price"])),
            DELAYED_MODE
            if conn.execute(
                "SELECT 1 FROM delayed_equity_executions WHERE order_id=?", (t["entry_order_id"],)
            ).fetchone()
            else LIVE_MODE,
            _fill_source(conn, t["entry_order_id"]),
            _fill_source(conn, t["exit_order_id"]),
        ),
    )


def _fill_source(conn: sqlite3.Connection, order_id: int | None) -> str | None:
    if order_id is None:
        return None
    row = conn.execute(
        "SELECT price_source FROM paper_fills WHERE order_id=? ORDER BY id LIMIT 1", (order_id,)
    ).fetchone()
    return str(row["price_source"]) if row else None


def _excursion(t: sqlite3.Row, exit_price: Decimal) -> tuple[str | None, str | None]:
    """Maximum favourable / adverse move in percent of the entry price (exit included)."""
    if t["best_price"] is None or t["worst_price"] is None:
        return None, None
    entry = Decimal(t["entry_price"])
    long = t["direction"] == "long"
    best, worst = Decimal(t["best_price"]), Decimal(t["worst_price"])
    best, worst = (
        (max(best, exit_price), min(worst, exit_price))
        if long
        else (min(best, exit_price), max(worst, exit_price))
    )
    sign = 1 if long else -1
    q = Decimal("0.0001")
    return (
        str((sign * (best - entry) / entry * 100).quantize(q)),
        str((sign * (worst - entry) / entry * 100).quantize(q)),
    )


def _is_fixture(conn: sqlite3.Connection, trade: sqlite3.Row) -> bool:
    row = conn.execute(
        "SELECT price_source FROM paper_fills WHERE order_id=?", (trade["entry_order_id"],)
    ).fetchone()
    return bool(
        row and str(row["price_source"]).startswith(("fixture:", f"{DELAYED_MODE}:fixture:"))
    )


def _std(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0
    mean = sum(values) / len(values)
    return math.sqrt(sum((v - mean) ** 2 for v in values) / (len(values) - 1))


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    n = len(rows)
    if n == 0:
        return {"trades": 0, "status": "NO_CLOSED_PAPER_TRADES"}
    nets = [Decimal(r["net_pnl"]) for r in rows]
    rets = [float(r["return_pct"]) for r in rows]
    wins = [x for x in nets if x > 0]
    losses = [x for x in nets if x <= 0]
    gross_win = sum(wins, Decimal(0))
    gross_loss = -sum(losses, Decimal(0))
    equity = peak = Decimal(0)
    max_dd = Decimal(0)
    for x in nets:
        equity += x
        peak = max(peak, equity)
        max_dd = max(max_dd, peak - equity)
    mean = sum(rets) / n
    sd = _std(rets)
    downside = [min(r, 0.0) for r in rets]
    dsd = math.sqrt(sum(d * d for d in downside) / n) if n else 0.0
    return {
        "trades": n,
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round(len(wins) / n, 4),
        "net_pnl": str(sum(nets, Decimal(0))),
        "fees": str(sum((Decimal(r["fees"]) for r in rows), Decimal(0))),
        "funding": str(sum((Decimal(r["funding"]) for r in rows), Decimal(0))),
        "profit_factor": (float(gross_win / gross_loss) if gross_loss > 0 else None),
        "expectancy": str(sum(nets, Decimal(0)) / n),
        "max_drawdown": str(max_dd),
        # Per-trade ratios (not annualized); None when undefined.
        "sharpe_per_trade": round(mean / sd, 4) if n >= 2 and sd > 0 else None,
        "sortino_per_trade": round(mean / dsd, 4) if n >= 2 and dsd > 0 else None,
        "signal_accuracy": round(sum(r["signal_correct"] for r in rows) / n, 4),
        "avg_holding_seconds": int(sum(r["holding_seconds"] for r in rows) / n),
    }


def _group(rows: list[dict[str, Any]], key: str) -> dict[str, Any]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        groups.setdefault(str(r[key]) if r[key] is not None else "none", []).append(r)
    return {k: summarize(v) for k, v in sorted(groups.items())}


def metrics(
    db: Database,
    market_id: str | None = None,
    include_fixture: bool = False,
    execution_mode: str = LIVE_MODE,
) -> dict[str, Any]:
    sql = "SELECT * FROM academy_feedback WHERE execution_mode=?"
    if execution_mode == LIVE_MODE:
        sql = (
            "SELECT * FROM academy_feedback "
            "WHERE (execution_mode IN (?, 'LIVE_PAPER') OR execution_mode IS NULL)"
        )
    args: list[Any] = [execution_mode]
    if market_id is not None:
        sql += " AND market_id=?"
        args.append(market_id)
    if not include_fixture:
        sql += " AND fixture=0"
    with db.connection() as conn:
        rows = [dict(r) for r in conn.execute(sql + " ORDER BY id", args)]
    overall = summarize(rows)
    drift: dict[str, Any] = {"status": "INSUFFICIENT_DATA", "min_trades": MIN_TRADES_FOR_DRIFT}
    if len(rows) >= MIN_TRADES_FOR_DRIFT:
        recent = summarize(rows[-DRIFT_WINDOW:])
        earlier = summarize(rows[:-DRIFT_WINDOW])
        delta = recent["win_rate"] - earlier["win_rate"]
        drift = {
            "status": "DEGRADED" if delta <= -0.15 else "STABLE",
            "recent_win_rate": recent["win_rate"],
            "earlier_win_rate": earlier["win_rate"],
            "delta": round(delta, 4),
        }
    if len(rows) < MIN_TRADES_FOR_RETRAIN_ADVICE:
        retrain = {"recommended": False, "reason": "INSUFFICIENT_DATA"}
    elif drift.get("status") == "DEGRADED" or Decimal(overall["expectancy"]) < 0:
        retrain = {"recommended": True, "reason": "NEGATIVE_EXPECTANCY_OR_DRIFT"}
    else:
        retrain = {"recommended": False, "reason": "PERFORMANCE_WITHIN_TOLERANCE"}
    return {
        "market_id": market_id,
        "include_fixture": include_fixture,
        "execution_mode": execution_mode,
        "feedback_count": len(rows),
        "overall": overall,
        "by_strategy": _group(rows, "strategy_id"),
        "by_regime": _group(rows, "regime"),
        "by_model": _group(rows, "model_id"),
        "drift": drift,
        "retraining": {
            **retrain,
            # Advice only: no automatic training run or champion change happens here.
            "automatic_model_change": False,
        },
    }


def feedback_count(db: Database, market_id: str) -> int:
    with db.connection() as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM academy_feedback WHERE market_id=? AND fixture=0", (market_id,)
        ).fetchone()[0]


__all__ = ["feedback_count", "metrics", "record_feedback", "summarize"]
