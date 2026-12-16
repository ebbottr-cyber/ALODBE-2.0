"""Auto-paper round-trip bookkeeping, written atomically with the fills.

Entry and exit rows are created by ``after_fill`` hooks that run inside the ledger's
fill transaction, so a crash can never leave a fill without its trade record (or the
reverse). Exits are full-position only.
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal

from alodbe.auto.academy import record_feedback
from alodbe.core.db import Database
from alodbe.data.delayed_equity import LIVE_MODE
from alodbe.data.delayed_equity import MODE as DELAYED_MODE
from alodbe.paper.ledger import AfterFill


def open_trade_hook(
    *,
    strategy_id: str,
    model_id: int | None,
    regime: str | None,
    stop_price: Decimal,
    take_price: Decimal,
    entry_reason: str,
    trail_pct: Decimal | None = None,
    signal_score: Decimal | None = None,
    model_version: str | None = None,
    risk_pct: Decimal | None = None,
) -> AfterFill:
    def hook(conn: sqlite3.Connection, fill: dict) -> None:
        if fill["previous_quantity"] != 0:
            raise ValueError("auto_entry_requires_flat_position")
        conn.execute(
            "INSERT INTO auto_paper_trades(market_id,account_id,symbol,direction,strategy_id,"
            "model_id,regime,entry_order_id,entry_price,quantity,entry_fee,stop_price,"
            "take_price,entry_reason,opened_at,status,trail_pct,initial_stop_price,best_price,"
            "worst_price,signal_score,model_version,risk_pct) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                fill["market_id"],
                fill["account_id"],
                fill["symbol"],
                "long" if fill["side"] == "buy" else "short",
                strategy_id,
                model_id,
                regime,
                fill["order_id"],
                str(fill["price"]),
                str(fill["quantity"]),
                str(fill["fee"]),
                str(stop_price),
                str(take_price),
                entry_reason,
                fill["filled_at"],
                "open",
                None if trail_pct is None else str(trail_pct),
                str(stop_price),
                str(fill["price"]),
                str(fill["price"]),
                None if signal_score is None else str(signal_score),
                model_version,
                None if risk_pct is None else str(risk_pct),
            ),
        )

    return hook


def track_excursion(db: Database, trade: dict, price: Decimal) -> dict:
    """Best/worst side-correct price since entry; a trailing stop only ever tightens.

    Returns the trade with the persisted values. Trades opened before V2.0.021 (no
    excursion columns) start tracking from the first managed price.
    """
    long = trade["direction"] == "long"
    best = Decimal(trade["best_price"] or trade["entry_price"])
    worst = Decimal(trade["worst_price"] or trade["entry_price"])
    best, worst = (
        (max(best, price), min(worst, price)) if long else (min(best, price), max(worst, price))
    )
    stop = Decimal(trade["stop_price"])
    if trade.get("trail_pct"):
        trail = Decimal(trade["trail_pct"])
        candidate = best * (1 - trail) if long else best * (1 + trail)
        if (long and candidate > stop) or (not long and candidate < stop):
            stop = candidate
    with db.transaction() as conn:
        conn.execute(
            "UPDATE auto_paper_trades SET best_price=?,worst_price=?,stop_price=? "
            "WHERE id=? AND status='open'",
            (str(best), str(worst), str(stop), trade["id"]),
        )
    return {**trade, "best_price": str(best), "worst_price": str(worst), "stop_price": str(stop)}


def close_trade_hook(trade_id: int, exit_reason: str) -> AfterFill:
    def hook(conn: sqlite3.Connection, fill: dict) -> None:
        trade = conn.execute(
            "SELECT * FROM auto_paper_trades WHERE id=? AND status='open'", (trade_id,)
        ).fetchone()
        if trade is None or trade["symbol"] != fill["symbol"]:
            raise ValueError("auto_exit_trade_not_open")
        if fill["new_quantity"] != 0 or Decimal(trade["quantity"]) != fill["quantity"]:
            raise ValueError("auto_exit_requires_full_position")
        funding = conn.execute(
            "SELECT amount FROM paper_funding WHERE account_id=? AND symbol=? "
            "AND funding_time>? AND funding_time<=?",
            (fill["account_id"], fill["symbol"], trade["opened_at"], fill["filled_at"]),
        ).fetchall()
        funding_total = sum((Decimal(r["amount"]) for r in funding), Decimal(0))
        gross = fill["realized_pnl"]
        net = gross - Decimal(trade["entry_fee"]) - fill["fee"] + funding_total
        conn.execute(
            "UPDATE auto_paper_trades SET exit_order_id=?,exit_price=?,exit_fee=?,exit_reason=?,"
            "closed_at=?,gross_pnl=?,funding=?,net_pnl=?,status='closed' WHERE id=?",
            (
                fill["order_id"],
                str(fill["price"]),
                str(fill["fee"]),
                exit_reason,
                fill["filled_at"],
                str(gross),
                str(funding_total),
                str(net),
                trade_id,
            ),
        )
        record_feedback(conn, trade_id, fill["filled_at"])

    return hook


def open_trades(db: Database, account_id: int) -> list[dict]:
    with db.connection() as conn:
        return [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM auto_paper_trades WHERE account_id=? AND status='open' ORDER BY id",
                (account_id,),
            )
        ]


def recent_trades(db: Database, market_id: str, limit: int = 50) -> list[dict]:
    with db.connection() as conn:
        return [
            dict(r)
            for r in conn.execute(
                "SELECT t.*, CASE WHEN d.order_id IS NULL THEN ? ELSE ? END AS execution_mode, "
                "d.observed_at AS entry_observed_at,e.observed_at AS exit_observed_at "
                "FROM auto_paper_trades t LEFT JOIN delayed_equity_executions d "
                "ON d.order_id=t.entry_order_id LEFT JOIN delayed_equity_executions e "
                "ON e.order_id=t.exit_order_id WHERE t.market_id=? ORDER BY t.id DESC LIMIT ?",
                (LIVE_MODE, DELAYED_MODE, market_id, limit),
            )
        ]


def reconcile(db: Database, account_id: int) -> list[str]:
    """Mismatches between open auto trades and ledger positions (empty = consistent)."""
    problems = []
    with db.connection() as conn:
        positions = {
            r["symbol"]: Decimal(r["quantity"])
            for r in conn.execute(
                "SELECT symbol, quantity FROM paper_positions WHERE account_id=?", (account_id,)
            )
            if Decimal(r["quantity"]) != 0
        }
        trades = {
            r["symbol"]: r
            for r in conn.execute(
                "SELECT * FROM auto_paper_trades WHERE account_id=? AND status='open'",
                (account_id,),
            )
        }
    for symbol, trade in trades.items():
        signed = Decimal(trade["quantity"]) * (1 if trade["direction"] == "long" else -1)
        if positions.get(symbol) != signed:
            problems.append(f"trade_position_mismatch:{symbol}")
    for symbol in positions.keys() - trades.keys():
        problems.append(f"position_without_auto_trade:{symbol}")
    return problems


__all__ = ["close_trade_hook", "open_trade_hook", "open_trades", "reconcile", "recent_trades"]
