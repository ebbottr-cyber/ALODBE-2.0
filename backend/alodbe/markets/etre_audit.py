"""Explicit offline/operator audit of the existing ETRE Binance paper runtime.

Reads only the original ledger and status report. Never starts a worker, places an
order, writes a ledger record, or treats realized cash flow as total trading P/L.
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from alodbe.markets.etre_bridge import read_etre_status

ACCOUNT = "etre_binance_usdm"
MARKET = "BINANCE_USDM"


def _matches(value: object, reference: object) -> bool:
    try:
        return math.isclose(float(value), float(reference), rel_tol=1e-9, abs_tol=1e-6)
    except (TypeError, ValueError, OverflowError):
        return False


def audit_runtime(root: Path, now: datetime) -> dict:
    root = root.resolve()
    report_path = root / "status.json"
    ledger_path = root / "etre-paper.sqlite3"
    result = {
        "market": MARKET,
        "account": ACCOUNT,
        "currency": "USDT",
        "real_orders_allowed": False,
        "execution_authorized": False,
        "source_write_allowed": False,
        "status": "unreconciled",
        "checks": {},
        "today_realized_cash_flow": None,
        "today_equity_change": None,
    }
    before = read_etre_status(report_path, now)
    if before["status"] != "fresh_report" or not ledger_path.is_file():
        return {**result, "reason": "fresh_report_or_ledger_missing"}

    stamp = before["reported_at"]
    midnight = datetime.fromtimestamp(stamp, UTC).replace(
        hour=0, minute=0, second=0, microsecond=0
    ).timestamp()
    try:
        with closing(
            sqlite3.connect(ledger_path.as_uri() + "?mode=ro", uri=True, timeout=1)
        ) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA query_only = ON")
            conn.execute("BEGIN")
            account = conn.execute(
                "SELECT market,currency FROM accounts WHERE id=?", (ACCOUNT,)
            ).fetchone()
            if account is None or (account["market"], account["currency"]) != (MARKET, "USDT"):
                return {**result, "reason": "account_identity_mismatch"}

            totals = dict(
                conn.execute(
                    "SELECT kind,COALESCE(SUM(delta),0) FROM balance_events "
                    "WHERE account_id=? GROUP BY kind",
                    (ACCOUNT,),
                ).fetchall()
            )
            last_event = conn.execute(
                "SELECT MAX(created_at) FROM balance_events WHERE account_id=?", (ACCOUNT,)
            ).fetchone()[0]
            positions = conn.execute(
                "SELECT COUNT(*),COALESCE(SUM(margin),0) FROM positions "
                "WHERE account_id=? AND status='OPEN'",
                (ACCOUNT,),
            ).fetchone()
            cash_flow = conn.execute(
                "SELECT COALESCE(SUM(delta),0) FROM balance_events WHERE account_id=? "
                "AND created_at>=? AND created_at<=? "
                "AND kind IN ('realized_pnl','fee','funding')",
                (ACCOUNT, midnight, stamp),
            ).fetchone()[0]
            openings = conn.execute(
                "SELECT equity FROM equity_snapshots WHERE account_id=? AND created_at=? "
                "LIMIT 2",
                (ACCOUNT, midnight),
            ).fetchall()
            other_flows = conn.execute(
                "SELECT COUNT(*) FROM balance_events WHERE account_id=? AND created_at>=? "
                "AND created_at<=? AND kind NOT IN "
                "('realized_pnl','fee','funding','margin_lock','margin_release')",
                (ACCOUNT, midnight, stamp),
            ).fetchone()[0]
    except (sqlite3.Error, OSError, ValueError, OverflowError):
        return {**result, "reason": "ledger_read_failed"}

    after = read_etre_status(report_path, now)
    if after != before or (last_event is not None and last_event > stamp):
        return {**result, "reason": "concurrent_worker_update_retry"}
    summary = before["summary"]
    if any(not isinstance(v, (int, float)) or not math.isfinite(v) for v in totals.values()):
        return {**result, "reason": "invalid_ledger_totals"}
    if not isinstance(cash_flow, (int, float)) or not math.isfinite(cash_flow):
        return {**result, "reason": "invalid_daily_cash_flow"}
    expected = {
        "available": sum(totals.values()),
        "locked_margin": positions[1],
        "open_positions": positions[0],
        "realized_pnl": totals.get("realized_pnl", 0),
        "fees_paid": -totals.get("fee", 0),
        "funding_pnl": totals.get("funding", 0),
    }
    checks = {name: _matches(value, summary.get(name)) for name, value in expected.items()}
    unrealized = summary.get("unrealized_pnl")
    equity = summary.get("equity")
    if unrealized is not None and equity is not None:
        checks["reported_equity_arithmetic"] = _matches(
            expected["available"] + expected["locked_margin"] + unrealized, equity
        )
    else:
        checks["reported_equity_arithmetic"] = None
    if not all(value is True for key, value in checks.items() if key != "reported_equity_arithmetic"):
        return {**result, "checks": checks, "reason": "ledger_report_mismatch"}
    if checks["reported_equity_arithmetic"] is False:
        return {**result, "checks": checks, "reason": "equity_arithmetic_mismatch"}

    equity_change = None
    if (
        len(openings) == 1
        and other_flows == 0
        and equity is not None
        and isinstance(openings[0][0], (int, float))
        and math.isfinite(openings[0][0])
    ):
        equity_change = equity - openings[0][0]
    return {
        **result,
        "status": "ledger_balances_reconciled",
        "checks": checks,
        "reported_at": stamp,
        "period_start_utc": datetime.fromtimestamp(midnight, UTC).isoformat(),
        "today_realized_cash_flow": cash_flow,
        "today_equity_change": equity_change,
        "mark_prices_independently_verified": False,
        "notes": "Realized cash flow includes booked fees and funding, not unrealized P/L.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, required=True)
    args = parser.parse_args()
    result = audit_runtime(args.runtime, datetime.now(UTC))
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    raise SystemExit(0 if result["status"] == "ledger_balances_reconciled" else 2)


if __name__ == "__main__":
    main()
