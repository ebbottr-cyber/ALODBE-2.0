"""Central risk manager.

Every paper order of every market passes through :meth:`RiskManager.check` before the
ledger records it. Limits are persisted in SQLite. The manager is a pure decision
function over an account snapshot, so it can be reused unchanged by backtests.

Kill-switch scope: the global switch blocks every *risk-increasing* paper order of
every market in this ledger. Orders that only reduce or close an existing position stay
allowed (so exposure can always be taken down), as with a per-market stop
(``trading_enabled=False``). The switch has no authority over processes outside this
ledger (for example the external ETRE worker); their state is only observed.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from decimal import Decimal

from alodbe.core.clock import Clock, utc_iso
from alodbe.core.db import Database
from alodbe.core.safety import TradingMode
from alodbe.markets.base import MarketEngine, OrderRequest
from alodbe.markets.bealod_strategy import MAX_OPEN_POSITIONS as BEALOD_MAX_OPEN_POSITIONS
from alodbe.risk.models import (
    AccountSnapshot,
    MarketExposure,
    RiskDecision,
    RiskLimits,
    mark_age_limit,
)

KILL_SWITCH_KEY = "risk.kill_switch"


class RiskManager:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock

    # --- configuration -----------------------------------------------------
    def kill_switch_active(self, conn: sqlite3.Connection | None = None) -> bool:
        if conn is None:
            with self._db.connection() as read_conn:
                return self.kill_switch_active(read_conn)
        row = conn.execute("SELECT value FROM settings WHERE key=?", (KILL_SWITCH_KEY,)).fetchone()
        return bool(row and json.loads(row["value"]))

    def set_kill_switch(self, active: bool) -> None:
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO settings(key,value,updated_at) VALUES(?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, "
                "updated_at=excluded.updated_at",
                (KILL_SWITCH_KEY, json.dumps(active), utc_iso(self._clock.now())),
            )

    def get_limits(self, market_id: str, conn: sqlite3.Connection | None = None) -> RiskLimits:
        if conn is None:
            with self._db.connection() as read_conn:
                return self.get_limits(market_id, read_conn)
        row = conn.execute(
            "SELECT payload FROM risk_limits WHERE market_id=?", (market_id,)
        ).fetchone()
        limits = RiskLimits.model_validate_json(row["payload"]) if row else RiskLimits()
        if market_id == "bealod_solana" and limits.max_open_positions > BEALOD_MAX_OPEN_POSITIONS:
            return limits.model_copy(update={"max_open_positions": BEALOD_MAX_OPEN_POSITIONS})
        return limits

    def set_limits(self, engine: MarketEngine, limits: RiskLimits) -> RiskLimits:
        spec = engine.spec
        if spec.id == "bealod_solana" and limits.max_open_positions > BEALOD_MAX_OPEN_POSITIONS:
            raise ValueError("BEALOD maximum open positions is five")
        if limits.max_leverage > spec.max_leverage:
            raise ValueError(f"max_leverage exceeds {spec.name} maximum of {spec.max_leverage}")
        if limits.allow_short and not spec.supports_short:
            raise ValueError(f"{spec.name} does not support short selling")
        if limits.max_order_notional > limits.max_position_notional:
            raise ValueError("max_order_notional cannot exceed max_position_notional")
        if limits.max_position_notional > limits.max_market_exposure:
            raise ValueError("max_position_notional cannot exceed max_market_exposure")
        with self._db.transaction() as conn:
            conn.execute(
                "INSERT INTO risk_limits(market_id,payload,updated_at) VALUES(?,?,?) "
                "ON CONFLICT(market_id) DO UPDATE SET payload=excluded.payload, "
                "updated_at=excluded.updated_at",
                (spec.id, limits.model_dump_json(), utc_iso(self._clock.now())),
            )
        return limits

    # --- decision ------------------------------------------------------------
    def check(
        self,
        engine: MarketEngine,
        order: OrderRequest,
        snapshot: AccountSnapshot,
        at: datetime | None = None,
        limits: RiskLimits | None = None,
        kill_switch: bool | None = None,
        market: MarketExposure | None = None,
        fee: Decimal = Decimal(0),
    ) -> RiskDecision:
        """Decide one order. ``snapshot`` must mark the traded symbol at the order price.

        ``fee`` is the order's paper fee; loss limits are evaluated *after* it.
        """
        at = at or self._clock.now()
        limits = limits or self.get_limits(engine.id)
        kill_switch = self.kill_switch_active() if kill_switch is None else kill_switch
        reasons: list[str] = []

        if order.mode is not TradingMode.PAPER:
            reasons.append("live_trading_forbidden")
        if limits.enforce_session and not engine.is_session_open(at):
            reasons.append("market_session_closed")

        signed_qty = order.quantity if order.side == "buy" else -order.quantity
        current = snapshot.position(order.symbol)
        current_qty = current.quantity if current else Decimal(0)
        new_qty = current_qty + signed_qty
        # Crossing zero opens a new exposure, even if absolute size decreases.
        increases_risk = current_qty * new_qty < 0 or abs(new_qty) > abs(current_qty)
        if not increases_risk:
            # Reduce/close only: never blocked by stops or entry limits.
            return RiskDecision(approved=not reasons, reasons=tuple(reasons))

        if kill_switch:
            reasons.append("kill_switch_active")
        if not engine.enabled or not limits.trading_enabled:
            reasons.append("market_trading_disabled")
        if order.quantity * order.price > limits.max_order_notional:
            reasons.append("max_order_notional_exceeded")
        if new_qty < 0 and not (limits.allow_short and engine.spec.supports_short):
            reasons.append("short_selling_not_allowed")

        new_position_notional = abs(new_qty) * order.price
        if new_position_notional > limits.max_position_notional:
            reasons.append("max_position_notional_exceeded")

        opens_new = current_qty == 0
        open_symbols = {p.symbol for p in snapshot.positions if p.quantity != 0}
        max_open = limits.max_open_positions
        if engine.id == "bealod_solana":
            max_open = min(max_open, BEALOD_MAX_OPEN_POSITIONS)
        if opens_new and len(open_symbols) >= max_open:
            reasons.append("max_open_positions_reached")
        if market is not None:
            if (
                engine.id == "bealod_solana"
                and opens_new
                and market.open_positions >= BEALOD_MAX_OPEN_POSITIONS
            ):
                reasons.append("bealod_global_max_open_positions_reached")
            if market.gross_exposure + new_position_notional > limits.max_market_exposure:
                reasons.append("max_market_exposure_exceeded")

        # Exposure after the trade, marking the traded symbol at the order price.
        other = sum(
            (p.notional for p in snapshot.positions if p.symbol != order.symbol), Decimal(0)
        )
        equity = snapshot.equity
        if equity <= 0:
            reasons.append("non_positive_equity")
        elif (other + new_position_notional) / equity > limits.max_leverage:
            reasons.append("max_leverage_exceeded")
        daily = snapshot.daily_pnl
        if daily is None:
            # Never guess the day start (an earlier loss could be hidden).
            reasons.append("day_start_equity_unknown")
        elif daily - fee <= -limits.max_daily_loss:
            reasons.append("max_daily_loss_reached")
        post_fee = equity - fee
        peak = max(snapshot.peak_equity or equity, equity)
        if peak > 0 and (peak - post_fee) * 100 / peak >= limits.max_drawdown_pct:
            reasons.append("max_drawdown_reached")
        max_age = timedelta(seconds=mark_age_limit(engine.id, limits))
        if snapshot.oldest_other_mark_at is not None and at - snapshot.oldest_other_mark_at > (
            max_age
        ):
            reasons.append("stale_position_marks")
        if (
            market is not None
            and market.oldest_mark_at is not None
            and at - market.oldest_mark_at > max_age
        ):
            # Market-wide exposure is only meaningful with fresh marks on every account.
            reasons.append("stale_market_marks")

        return RiskDecision(approved=not reasons, reasons=tuple(reasons))
