"""Bounded isolated replay and reconciliation with the native Decimal reference."""

from __future__ import annotations

import json
import logging
import math
import os
import subprocess
import sys
import threading
from decimal import Decimal
from typing import Any

from alodbe.data.base import DataSourceError

log = logging.getLogger(__name__)
ENGINE_IDS = ("vectorbt", "nautilus")
_LOCK = threading.Lock()
MARKER = "ALODBE_SIMULATION_RESULT:"
MAX_BYTES = 4 * 1024 * 1024


def execute_replay(engine: str, plan: dict[str, Any]) -> dict[str, Any]:
    if engine not in ENGINE_IDS:
        raise ValueError("unknown_research_engine")
    if not _LOCK.acquire(blocking=False):
        raise DataSourceError("external_research_worker_busy")
    try:
        payload = json.dumps({**plan, "engine": engine}, allow_nan=False).encode("utf-8")
        if len(payload) > MAX_BYTES:
            raise DataSourceError("external_research_input_limit")
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("ALODBE_")}
        env.update(
            OMP_NUM_THREADS="1",
            OPENBLAS_NUM_THREADS="1",
            MKL_NUM_THREADS="1",
            NUMBA_NUM_THREADS="1",
            PYTHONDONTWRITEBYTECODE="1",
        )
        try:
            run = subprocess.run(
                [sys.executable, "-m", "alodbe.ai.simulation_worker"],
                input=payload,
                capture_output=True,
                timeout=180,
                env=env,
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError) as exc:
            raise DataSourceError("external_research_worker_timeout_or_unavailable") from exc
        if run.returncode != 0:
            log.warning(
                "Research worker %s failed: %s", engine, run.stderr[-4000:].decode(errors="replace")
            )
            raise DataSourceError(f"{engine}_research_worker_failed")
        if len(run.stdout) > MAX_BYTES:
            raise DataSourceError("external_research_output_limit")
        records = [
            line[len(MARKER) :]
            for line in run.stdout.decode("utf-8", errors="replace").splitlines()
            if line.startswith(MARKER)
        ]
        if len(records) != 1:
            raise DataSourceError("external_research_result_missing")
        result = json.loads(records[0])
        return reconcile(engine, plan, result)
    finally:
        _LOCK.release()


def reconcile(engine: str, plan: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    expected = plan["orders"]
    fills = result["fills"]
    if not isinstance(fills, list) or len(fills) > len(plan["opens"]) * 2:
        raise DataSourceError("invalid_external_fill_count")
    mismatches = []
    expected_by_index = {o["index"]: o for o in expected}
    by_index = {}
    cash = Decimal(plan["initial_cash"])
    quantity = Decimal(0)
    fees = Decimal(0)
    normalized = []
    previous_index = -1
    price_tolerance = Decimal("0.000001") if engine == "nautilus" else Decimal("0.0000001")
    fee_tolerance = Decimal("0.01") if engine == "nautilus" else Decimal("0.0000001")
    for fill in fills:
        index = fill["index"]
        if not isinstance(index, int) or not previous_index <= index < len(plan["opens"]):
            raise DataSourceError("invalid_external_fill_index")
        previous_index = index
        qty, price, fee = (Decimal(fill[k]) for k in ("quantity", "price", "fee"))
        if (
            not all(v.is_finite() for v in (qty, price, fee))
            or qty <= 0
            or qty != qty.to_integral_value()
            or price <= 0
            or fee < 0
            or fill["side"] not in ("buy", "sell")
        ):
            raise DataSourceError("invalid_external_fill_values")
        old = by_index.get(index)
        if old is not None:
            mismatches.append(f"multiple_fills_at_{index}")
        by_index[index] = fill
        order = expected_by_index.get(index)
        if (
            order is None
            or order["side"] != fill["side"]
            or Decimal(order["quantity"]) != qty
            or abs(Decimal(order["simulated_price"]) - price) > price_tolerance
            or abs(Decimal(order["fee"]) - fee) > fee_tolerance
        ):
            mismatches.append(f"fill_difference_at_{index}")
        if fill["side"] == "buy":
            cash -= qty * price + fee
            quantity += qty
        else:
            cash += qty * price - fee
            quantity -= qty
        if quantity < 0 or cash < -Decimal("0.01"):
            mismatches.append(f"cash_or_position_violation_at_{index}")
        fees += fee
        normalized.append(
            {
                **fill,
                "simulated_open_utc": plan["timestamps"][index],
            }
        )
    for index in expected_by_index:
        if index not in by_index:
            mismatches.append(f"missing_fill_at_{index}")
    equity = cash + quantity * Decimal(plan["closes"][-1])
    initial = Decimal(plan["initial_cash"])
    engine_equity = result.get("engine_ending_equity")
    if engine_equity is not None:
        if not math.isfinite(float(engine_equity)):
            raise DataSourceError("invalid_external_engine_equity")
        if abs(Decimal(engine_equity) - equity) > Decimal("0.01"):
            mismatches.append("engine_equity_difference")
    return {
        "engine": engine,
        "library_version": result["library_version"],
        "execution_assumption": result["execution_assumption"],
        "reconciliation": "DIFFERENCE" if mismatches else "MATCH",
        "mismatch_count": len(mismatches),
        "mismatches": mismatches[:50],
        "planned_orders": len(expected),
        "simulated_fills": len(fills),
        "fees_paid": str(fees),
        "ending_cash_from_fills": str(cash),
        "ending_equity_from_fills": str(equity),
        "net_pnl_from_fills": str(equity - initial),
        "engine_ending_equity": engine_equity,
        "recent_fills": normalized[-50:],
        "real_orders_allowed": False,
        "execution_enabled": False,
        "liquidity_verified": False,
        "research_only": True,
    }
