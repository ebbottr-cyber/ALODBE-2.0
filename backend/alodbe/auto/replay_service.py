"""Equity REPLAY runs: per-market, under the research gate, stored apart from the ledger.

Each run reads historical bars from an approved DataSourceRegistry adapter of that
market (V131 archive, market CSV or equity updates), applies the market's central
RiskLimits read-only, and writes only ``replay_runs`` / ``replay_trades``. Nothing
here can create a paper account, an order or a fill, or change a strategy or model.
"""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from typing import Any

from alodbe.auto import equity_replay as er
from alodbe.core.clock import Clock, utc_iso
from alodbe.core.db import Database
from alodbe.core.resources import ResearchGate
from alodbe.data.base import DataSourceError, Timeframe
from alodbe.data.registry import DataSourceRegistry
from alodbe.markets.registry import MarketRegistry
from alodbe.risk.manager import RiskManager

#: Commission per side used when the operator gives none (same table as optimization).
DEFAULT_FEE_BPS = {"bist": 10, "nasdaq": 2, "nyse": 2, "xetra": 5}
DEFAULT_SLIPPAGE_BPS = {"bist": 5, "nasdaq": 5, "nyse": 5, "xetra": 5}


class EquityReplayService:
    def __init__(
        self,
        db: Database,
        data: DataSourceRegistry,
        markets: MarketRegistry,
        risk: RiskManager,
        gate: ResearchGate,
        clock: Clock,
    ) -> None:
        self._db = db
        self._data = data
        self._markets = markets
        self._risk = risk
        self._gate = gate
        self._clock = clock

    def run(
        self,
        market_id: str,
        symbol: str,
        adapter_id: str,
        timeframe: str = "1d",
        start: datetime | None = None,
        end: datetime | None = None,
        initial_cash: Decimal | None = None,
        fee_bps: Decimal | None = None,
        slippage_bps: Decimal | None = None,
    ) -> dict[str, Any]:
        if market_id not in er.MARKETS:
            raise ValueError("unsupported_replay_market")
        if timeframe not in er.TIMEFRAMES:
            raise ValueError("unsupported_replay_timeframe")
        for value in (start, end):
            if value is not None and value.utcoffset() is None:
                raise ValueError("replay_range_must_be_timezone_aware")
        if start and end and start >= end:
            raise ValueError("invalid_replay_range")
        adapter = self._data.get(adapter_id)  # KeyError if unknown
        if market_id not in adapter.info.markets:
            raise ValueError("dataset_market_mismatch")
        engine = self._markets.get(market_id)
        symbol = engine.normalize_symbol(symbol)
        cfg = er.ReplayConfig(
            initial_cash=initial_cash or Decimal(10000),
            fee_bps=fee_bps if fee_bps is not None else Decimal(DEFAULT_FEE_BPS[market_id]),
            slippage_bps=(
                slippage_bps
                if slippage_bps is not None
                else Decimal(DEFAULT_SLIPPAGE_BPS[market_id])
            ),
            quantity_step=engine.spec.quantity_step,
            timeframe=timeframe,
        )
        cfg.validate()
        # A copy of the central limits: replay can read them but never change them.
        limits = self._risk.get_limits(market_id).model_copy()
        token = self._gate.acquire("simulation")  # ResearchBlocked if busy / low memory
        try:
            try:
                candles = adapter.fetch_candles(
                    symbol, Timeframe(timeframe), start=start, end=end, limit=er.MAX_BARS
                )
                if len(candles) < er.SLOW + 2:
                    raise ValueError("insufficient_replay_bars")
                report = er.replay(market_id, candles, config=cfg, limits=limits)
                report["data"] = {
                    "adapter_id": adapter_id,
                    "symbol": symbol,
                    "timeframe": timeframe,
                    "currency": engine.spec.quote_currency,
                    "requested_start": start.isoformat() if start else None,
                    "requested_end": end.isoformat() if end else None,
                    "execution_price_source": False,
                }
                status, error = "completed", None
            except (DataSourceError, ValueError, OSError) as exc:
                report, status, error = None, "failed", str(exc)[:300]
        finally:
            self._gate.release(token)
        return self._store(
            market_id, symbol, adapter_id, timeframe, engine, cfg, report, status, error
        )

    def _store(self, market_id, symbol, adapter_id, timeframe, engine, cfg, report, status, error):
        with self._db.transaction() as conn:
            cur = conn.execute(
                "INSERT INTO replay_runs(market_id,symbol,adapter_id,timeframe,strategy_id,"
                "strategy_version,mode,currency,config,input_sha256,status,report,error,"
                "created_at) VALUES(?,?,?,?,?,?,'REPLAY',?,?,?,?,?,?,?)",
                (
                    market_id,
                    symbol,
                    adapter_id,
                    timeframe,
                    er.STRATEGY_ID,
                    er.STRATEGY_VERSION,
                    engine.spec.quote_currency,
                    json.dumps(cfg.as_json(), sort_keys=True),
                    report["input_sha256"] if report else None,
                    status,
                    json.dumps(report) if report else None,
                    error,
                    utc_iso(self._clock.now()),
                ),
            )
            run_id = int(cur.lastrowid)
            for t in (report or {}).get("trades", []):
                conn.execute(
                    "INSERT INTO replay_trades(run_id,seq,market_id,symbol,direction,entry_at,"
                    "entry_price,exit_at,exit_price,quantity,commission,slippage,net_pnl,"
                    "entry_reason,exit_reason,status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        run_id,
                        t["seq"],
                        market_id,
                        symbol,
                        t["direction"],
                        t["entry_at"],
                        t["entry_price"],
                        t["exit_at"],
                        t["exit_price"],
                        t["quantity"],
                        t["commission"],
                        t["slippage"],
                        t["net_pnl"],
                        t["entry_reason"],
                        t["exit_reason"],
                        t["status"],
                    ),
                )
        return self.get(run_id)

    def get(self, run_id: int) -> dict[str, Any]:
        with self._db.connection() as conn:
            row = conn.execute("SELECT * FROM replay_runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise KeyError(run_id)
        return self._row(row, full=True)

    def list(self, market_id: str | None = None) -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM replay_runs", ()
        if market_id:
            sql, args = sql + " WHERE market_id=?", (market_id,)
        with self._db.connection() as conn:
            rows = conn.execute(sql + " ORDER BY id DESC LIMIT 50", args).fetchall()
        return [self._row(r, full=False) for r in rows]

    def academy_rows(self, limit: int = 200) -> list[dict[str, Any]]:
        """Closed replay trades for the Academy, always labelled REPLAY (never live)."""
        with self._db.connection() as conn:
            rows = conn.execute(
                "SELECT t.*, r.strategy_id, r.strategy_version, r.adapter_id, r.timeframe "
                "FROM replay_trades t JOIN replay_runs r ON r.id=t.run_id "
                "WHERE t.status='closed' ORDER BY t.id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            {
                **dict(r),
                "execution_mode": "REPLAY",
                "data_source": r["adapter_id"],
                "counts_as_live_performance": False,
            }
            for r in rows
        ]

    @staticmethod
    def _row(row, full: bool) -> dict[str, Any]:
        out = dict(row)
        out["config"] = json.loads(out["config"])
        report = json.loads(out.pop("report")) if out.get("report") else None
        if full:
            out["report"] = report
        else:
            out["metrics"] = report["metrics"] if report else None
            out["data_quality"] = report["data_quality"]["status"] if report else None
        out["counts_as_live_performance"] = False
        return out


__all__ = ["EquityReplayService"]
