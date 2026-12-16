"""Runs strategy optimizations one at a time under the shared research gate.

The gate is the same one training and simulation use, so an optimization never runs
next to a training job and only starts when host memory admits it. Results are stored
as reports; nothing here changes an active strategy or a paper worker.
"""

from __future__ import annotations

import json
import threading
from typing import Any

from alodbe.ai import optimizer
from alodbe.core.clock import Clock, utc_iso
from alodbe.core.db import Database
from alodbe.core.resources import ResearchGate
from alodbe.data.base import DataSourceError, Timeframe
from alodbe.data.registry import DataSourceRegistry

#: Round-trip cost assumption per side (fee + slippage), in basis points.
COST_BPS = {
    "bist": 15,
    "nasdaq": 7,
    "nyse": 7,
    "xetra": 10,
    "binance_futures": 6,
    "bealod_solana": 80,
}
PERIODS_PER_YEAR = {
    ("equity", "1d"): 252.0,
    ("crypto", "1d"): 365.0,
    ("crypto", "4h"): 6 * 365.0,
    ("crypto", "1h"): 24 * 365.0,
    ("equity", "1h"): 252 * 7.0,
}
EQUITIES = ("bist", "nasdaq", "nyse", "xetra")
MAX_BARS = 20000


class OptimizationService:
    def __init__(
        self, db: Database, data: DataSourceRegistry, gate: ResearchGate, clock: Clock
    ) -> None:
        self._db = db
        self._data = data
        self._gate = gate
        self._clock = clock
        self._threads: list[threading.Thread] = []
        with db.transaction() as conn:  # a run cut off by a restart is not resumed silently
            conn.execute(
                "UPDATE strategy_optimizations SET status='failed',"
                "error='interrupted_by_restart_rerun_required',finished_at=? "
                "WHERE status='running'",
                (utc_iso(clock.now()),),
            )

    def submit(
        self,
        market_id: str,
        symbol: str,
        adapter_id: str,
        timeframe: str = "1d",
        families: list[str] | None = None,
        run_inline: bool = False,
    ) -> dict[str, Any]:
        if market_id not in COST_BPS:
            raise ValueError("unknown_market")
        families = families or list(optimizer.FAMILIES)
        if not families or not set(families) <= set(optimizer.FAMILIES):
            raise ValueError("unknown_strategy_family")
        tf = Timeframe(timeframe)
        kind = "equity" if market_id in EQUITIES else "crypto"
        if (kind, tf.value) not in PERIODS_PER_YEAR:
            raise ValueError("unsupported_timeframe_for_market")
        adapter = self._data.get(adapter_id)  # KeyError if unknown
        if market_id not in adapter.info.markets:
            raise ValueError("dataset_market_mismatch")
        token = self._gate.acquire("optimization")  # ResearchBlocked if busy / low memory
        try:
            with self._db.transaction() as conn:
                cur = conn.execute(
                    "INSERT INTO strategy_optimizations(market_id,symbol,adapter_id,timeframe,"
                    "families,status,progress,created_at) VALUES(?,?,?,?,?,'running',?,?)",
                    (
                        market_id,
                        symbol,
                        adapter_id,
                        tf.value,
                        json.dumps(families),
                        "[]",
                        utc_iso(self._clock.now()),
                    ),
                )
                run_id = int(cur.lastrowid)
        except BaseException:
            self._gate.release(token)
            raise
        args = (run_id, token, market_id, symbol, adapter_id, tf, families, kind)
        if run_inline:
            self._run(*args)
        else:
            thread = threading.Thread(
                target=self._run, args=args, daemon=True, name=f"optimization-{run_id}"
            )
            self._threads.append(thread)
            thread.start()
        return self.get(run_id)

    def _run(self, run_id, token, market_id, symbol, adapter_id, tf, families, kind) -> None:
        done: list[str] = []

        def progress(family: str) -> None:
            done.append(family)
            self._gate.recheck(token)  # stop between families if memory became short
            with self._db.transaction() as conn:
                conn.execute(
                    "UPDATE strategy_optimizations SET progress=? WHERE id=?",
                    (json.dumps(done), run_id),
                )

        try:
            candles = self._data.get(adapter_id).fetch_candles(symbol, tf, limit=MAX_BARS)
            bars = [
                optimizer.Bar(float(c.open), float(c.high), float(c.low), float(c.close))
                for c in candles
            ]
            report = optimizer.optimize(
                bars,
                families,
                cost_per_side=COST_BPS[market_id] / 10000,
                periods_per_year=PERIODS_PER_YEAR[(kind, tf.value)],
                progress=progress,
            )
            report["data"] = {
                "adapter_id": adapter_id,
                "symbol": symbol,
                "timeframe": tf.value,
                "first_bar": candles[0].open_time.isoformat() if candles else None,
                "last_bar": candles[-1].open_time.isoformat() if candles else None,
                "execution_price_source": False,
            }
            status, error = "completed", None
        except (DataSourceError, KeyError, ValueError, OSError) as exc:
            report, status, error = None, "failed", str(exc)[:300]
        finally:
            self._gate.release(token)
        with self._db.transaction() as conn:
            conn.execute(
                "UPDATE strategy_optimizations SET status=?,decision=?,report=?,error=?,"
                "finished_at=? WHERE id=?",
                (
                    status,
                    report.get("decision") if report else None,
                    json.dumps(report) if report else None,
                    error,
                    utc_iso(self._clock.now()),
                    run_id,
                ),
            )

    def get(self, run_id: int) -> dict[str, Any]:
        with self._db.connection() as conn:
            row = conn.execute(
                "SELECT * FROM strategy_optimizations WHERE id=?", (run_id,)
            ).fetchone()
        if row is None:
            raise KeyError(run_id)
        return self._row(row)

    def list(self, market_id: str | None = None) -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM strategy_optimizations", []
        if market_id:
            sql, args = sql + " WHERE market_id=?", [market_id]
        with self._db.connection() as conn:
            rows = conn.execute(sql + " ORDER BY id DESC LIMIT 50", args).fetchall()
        return [self._row(r) for r in rows]

    @staticmethod
    def _row(row) -> dict[str, Any]:
        out = dict(row)
        for key in ("families", "progress", "report"):
            out[key] = json.loads(out[key]) if out[key] else None
        out["active_strategy_changed"] = False
        return out

    def join(self, timeout: float = 30.0) -> None:
        for thread in self._threads:
            thread.join(timeout)
