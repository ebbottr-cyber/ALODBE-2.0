"""Honest per-market automatic Paper status, read from the real worker.

``auto_paper`` is the worker state (STOPPED, WARMUP, READY, AUTO_PAPER_RUNNING, HOLD,
RISK_STOP, DATA_STALE, BLOCKED, ERROR). A market whose execution chain has a missing
link (quote source, signal contract, account) is BLOCKED with that link named, even
before activation; AUTO_PAPER_RUNNING only comes from a completed worker cycle.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from alodbe.auto.academy import feedback_count
from alodbe.auto.worker import AutoPaperWorker
from alodbe.markets.base import MarketEngine


def market_automation(
    engine: MarketEngine,
    *,
    worker: AutoPaperWorker,
    champion: dict | None = None,
    account: dict | None = None,
) -> dict:
    status = worker.status()
    blockers: list[str] = list(worker.automation.blockers())
    preflight = blockers[0] if blockers else None
    state = status["state"]
    if not status["enabled"]:
        state = "BLOCKED" if preflight else "STOPPED"
        if not preflight:
            blockers.append("operator_activation_required")
    elif state in ("BLOCKED", "ERROR") and status["reason"] and status["reason"] not in blockers:
        blockers.append(status["reason"])
    last_no_trade = next(
        (e for e in worker.events(20) if e["kind"] in ("no_trade", "reconciliation", "error")),
        None,
    )
    result: dict[str, Any] = {
        "auto_paper": state,
        "blockers": blockers,
        "strategy": worker.automation.strategy_id,
        "worker": status,
        "ai_model": status["ai_model"],
        # Research champion chosen by an operator; it never places or sizes orders.
        "promoted_ai_model": (
            {"model_id": champion["model_id"], "promoted_at": champion["promoted_at"]}
            if champion
            else None
        ),
        "model_promotion_requires_operator": True,
        "no_trade_reason": (
            last_no_trade["detail"].get("reason") if last_no_trade else status["reason"]
        ),
        "academy_feedback_count": feedback_count(worker.db, engine.id),
        "history": _history(worker, engine.id),
        "auto_account": None,
    }
    if account is not None:
        result["auto_account"] = {
            "id": account["id"],
            "currency": account["currency"],
            "cash": account["cash"],
            "equity": account["equity"],
            "daily_pnl": account["daily_pnl"],
            "total_pnl": str(Decimal(account["equity"]) - Decimal(account["initial_cash"])),
            "open_positions": account["open_positions"],
            "drawdown_pct": account["drawdown_pct"],
        }
    return result


def _history(worker: AutoPaperWorker, market_id: str) -> dict:
    """Closed automatic Paper trades of this market (fixture runs included, labelled)."""
    with worker.db.connection() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n, MAX(closed_at) AS last FROM auto_paper_trades "
            "WHERE market_id=? AND status='closed'",
            (market_id,),
        ).fetchone()
        open_n = conn.execute(
            "SELECT COUNT(*) FROM auto_paper_trades WHERE market_id=? AND status='open'",
            (market_id,),
        ).fetchone()[0]
    return {"closed_trades": row["n"], "last_closed_at": row["last"], "open_trades": open_n}


__all__ = ["market_automation"]
