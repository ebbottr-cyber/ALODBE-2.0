"""Read-only observation of the existing, isolated ETRE Binance paper worker.

No process control, exchange client, ledger writes, or Hyperliquid integration.
A reported worker state is not a verified source or an execution authorization.
"""

from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path

STRATEGY = "ETRE_LEVERAGED_TREND"
UPSTREAM_COMMIT = "64403d68fee702d32a6a938fdfa5efd4fe444e5a"
MAX_STATUS_BYTES = 2 * 1024 * 1024
MAX_AGE_SECONDS = 20


def _finite(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def read_etre_status(path: Path | None, now: datetime) -> dict:
    result = {
        "strategy": STRATEGY,
        "market": "BINANCE_USDM",
        "mode": "paper",
        "real_orders_allowed": False,
        "execution_managed_externally": True,
        "central_risk_linked": False,
        "worker_identity_verified": False,
        "status": "not_configured",
        "entry_enabled_reported": None,
        "summary": None,
    }
    if path is None:
        return result
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_STATUS_BYTES + 1)
        if len(raw) > MAX_STATUS_BYTES:
            raise ValueError("status_too_large")
        payload = json.loads(raw)
        if not isinstance(payload, dict) or payload.get("real_orders_allowed") is not False:
            raise ValueError("unsafe_status")
        stamp = payload.get("updated_at")
        if not _finite(stamp):
            raise ValueError("invalid_timestamp")
        age = now.timestamp() - stamp
        if not 0 <= age <= MAX_AGE_SECONDS:
            return {**result, "status": "stale"}
        if payload.get("state") != "RUNNING":
            return {**result, "status": "worker_not_running"}
        markets = payload.get("markets")
        if not isinstance(markets, list):
            raise ValueError("invalid_markets")
        rows = [
            item
            for item in markets
            if isinstance(item, dict) and item.get("market") == "BINANCE_USDM"
        ]
        if len(rows) != 1:
            raise ValueError("binance_identity_missing_or_duplicate")
        row = rows[0]
        if (
            row.get("strategy") != STRATEGY
            or row.get("upstream_commit") != UPSTREAM_COMMIT
            or row.get("mode") != "PAPER"
            or row.get("real_orders_allowed") is not False
            or not isinstance(row.get("entry_enabled"), bool)
            or not isinstance(row.get("killed"), bool)
            or not isinstance(row.get("blocks"), list)
        ):
            raise ValueError("unexpected_worker_identity")
        summary = row.get("summary")
        if not isinstance(summary, dict):
            raise ValueError("summary_missing")
        if summary.get("currency") != "USDT" or summary.get("id") != "etre_binance_usdm":
            raise ValueError("account_identity_mismatch")
        fields = (
            "available",
            "locked_margin",
            "realized_pnl",
            "unrealized_pnl",
            "funding_pnl",
            "fees_paid",
            "equity",
            "open_positions",
        )
        values = {key: summary.get(key) for key in fields}
        if any(value is not None and not _finite(value) for value in values.values()):
            raise ValueError("invalid_summary")
        return {
            **result,
            "status": "fresh_report",
            "reported_at": stamp,
            "entry_enabled_reported": row["entry_enabled"] and not row["killed"],
            "blocked_reported": bool(row["blocks"]) or row["killed"],
            "summary": {"currency": "USDT", **values},
        }
    except (OSError, ValueError, TypeError, OverflowError):
        return {**result, "status": "unavailable_or_invalid"}
