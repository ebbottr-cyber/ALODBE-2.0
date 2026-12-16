"""Per-market automatic Paper worker: scheduler, heartbeat, states, reconciliation.

Chain per cycle: data/signal -> (AI: only an operator-promoted model, and only if its
live inference is connected; otherwise MODEL_NOT_CONNECTED and the strategy runs
alone) -> fresh side-correct quote -> central risk inside the ledger transaction ->
paper fill -> trade bookkeeping -> marks, SL/TP and signal exits -> Academy feedback.

States: STOPPED, WARMUP, READY, AUTO_PAPER_RUNNING, HOLD, RISK_STOP, DATA_STALE,
BLOCKED, ERROR. ``AUTO_PAPER_RUNNING`` is shown only after a completed cycle with
fresh data that placed or managed paper positions. A worker never starts without an
explicit operator activation of a specific paper account; activation survives
restarts and is re-checked (reconciliation) before the first cycle.
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import ROUND_DOWN, Decimal
from typing import Any, Protocol

from alodbe.auto.signals import Signal, SignalSource
from alodbe.auto.trades import (
    close_trade_hook,
    open_trade_hook,
    open_trades,
    reconcile,
    track_excursion,
)
from alodbe.core.clock import Clock, utc_iso
from alodbe.core.db import Database
from alodbe.data.base import DataSourceError
from alodbe.data.delayed_equity import LIVE_MODE
from alodbe.data.quotes import (
    ExecutionQuote,
    QuoteProvider,
    check_quote_source,
    validate_quote,
)
from alodbe.markets.base import MarketEngine, OrderRequest, OrderValidationError
from alodbe.paper.ledger import LedgerError, PaperLedger
from alodbe.risk.manager import RiskManager

log = logging.getLogger(__name__)

STATES = (
    "STOPPED",
    "WARMUP",
    "READY",
    "AUTO_PAPER_RUNNING",
    "HOLD",
    "RISK_STOP",
    "DATA_STALE",
    "BLOCKED",
    "ERROR",
)
#: Higher wins when several symbols report different states in one cycle.
_PRIORITY = {s: i for i, s in enumerate(STATES)}
_PRIORITY.update({"AUTO_PAPER_RUNNING": 2, "HOLD": 1, "WARMUP": 3, "READY": 0})
RISK_STOP_REASONS = {
    "kill_switch_active",
    "market_trading_disabled",
    "max_daily_loss_reached",
    "max_drawdown_reached",
    "day_start_equity_unknown",
    "non_positive_equity",
}
#: Fraction of equity at risk between entry and stop on one new position.
RISK_PER_TRADE = Decimal("0.01")
MAX_EVENTS_PER_MARKET = 5000


@dataclass
class SymbolOutcome:
    symbol: str
    state: str
    reason: str
    order_id: int | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class CycleReport:
    state: str
    reason: str
    outcomes: list[SymbolOutcome]
    last_price_at: datetime | None = None
    last_signal: str | None = None
    last_signal_at: datetime | None = None


class MarketAutomation(Protocol):
    market_id: str
    strategy_id: str

    def blockers(self) -> list[str]: ...

    def preflight(self) -> str | None: ...

    def cycle(self, worker: AutoPaperWorker, account_id: int) -> CycleReport: ...


class ActivationBlocked(ValueError):
    """The market failed a preflight check; nothing was activated."""


def _aggregate(outcomes: list[SymbolOutcome], empty_reason: str) -> tuple[str, str]:
    if not outcomes:
        return "HOLD", empty_reason
    top = max(outcomes, key=lambda o: _PRIORITY.get(o.state, 0))
    return top.state, f"{top.symbol}:{top.reason}"


class AutoPaperWorker:
    def __init__(
        self,
        *,
        db: Database,
        ledger: PaperLedger,
        risk: RiskManager,
        clock: Clock,
        engine: MarketEngine,
        automation: MarketAutomation,
        interval_seconds: float,
        instance_id: str | None = None,
        champion: Callable[[str], dict | None] | None = None,
    ) -> None:
        self.db = db
        self.ledger = ledger
        self.risk = risk
        self.clock = clock
        self.engine = engine
        self.automation = automation
        self.interval = interval_seconds
        self.instance_id = instance_id or uuid.uuid4().hex
        self._champion = champion
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._cycle_lock = threading.Lock()
        self._errors = 0

    @property
    def market_id(self) -> str:
        return self.engine.id

    @property
    def execution_mode(self) -> str:
        return getattr(self.automation, "execution_mode", LIVE_MODE)

    # --- persistence ------------------------------------------------------------
    def _row(self) -> dict | None:
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT * FROM auto_paper_workers WHERE market_id=?", (self.market_id,)
            ).fetchone()
        return dict(row) if row is not None else None

    def _save(self, **fields: Any) -> None:
        now = utc_iso(self.clock.now())
        fields["updated_at"] = now
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO auto_paper_workers(market_id,state,updated_at) VALUES(?,?,?) "
                "ON CONFLICT(market_id) DO NOTHING",
                (self.market_id, "STOPPED", now),
            )
            cols = ", ".join(f"{k}=?" for k in fields)
            conn.execute(
                f"UPDATE auto_paper_workers SET {cols} WHERE market_id=?",
                (*fields.values(), self.market_id),
            )

    def event(
        self, kind: str, detail: dict, symbol: str | None = None, account_id: int | None = None
    ) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO auto_paper_events(market_id,account_id,at,kind,symbol,detail) "
                "VALUES(?,?,?,?,?,?)",
                (
                    self.market_id,
                    account_id,
                    utc_iso(self.clock.now()),
                    kind,
                    symbol,
                    json.dumps(detail, default=str, sort_keys=True)[:4000],
                ),
            )
            conn.execute(
                "DELETE FROM auto_paper_events WHERE market_id=? AND id <= "
                "(SELECT MAX(id) FROM auto_paper_events WHERE market_id=?) - ?",
                (self.market_id, self.market_id, MAX_EVENTS_PER_MARKET),
            )

    # --- operator control ----------------------------------------------------------
    def activation_phrase(self, account_id: int) -> str:
        prefix = "AUTO PAPER" if self.execution_mode == LIVE_MODE else "DELAYED AUTO PAPER"
        return f"{prefix} {self.market_id} {account_id}"

    def activate(self, account_id: int, confirmation: str, note: str) -> dict:
        if confirmation != self.activation_phrase(account_id):
            raise PermissionError("operator_confirmation_required")
        if not note.strip():
            raise ValueError("operator_note_required")
        account = self.ledger.get_account(account_id)  # LedgerError if missing
        if account["market_id"] != self.market_id:
            raise ValueError("account_market_mismatch")
        if account["currency"] != self.engine.spec.quote_currency:
            raise ValueError("account_currency_mismatch")
        # Only a market that passes its source, data and risk preflight can be activated;
        # a blocked one stays STOPPED and names its blocker.
        blocker = self.automation.preflight()
        if blocker is None:
            blocker = self._position_mode_blocker(account_id)
        if blocker is None and self.risk.kill_switch_active():
            blocker = "kill_switch_active"
        if blocker is None and not self.risk.get_limits(self.market_id).trading_enabled:
            blocker = "market_trading_disabled"
        if blocker is not None:
            raise ActivationBlocked(f"activation_blocked:{blocker}")
        now = utc_iso(self.clock.now())
        self._save(
            account_id=account_id,
            execution_mode=self.execution_mode,
            enabled=1,
            approved_note=note.strip()[:500],
            approved_at=now,
            state="READY",
            reason="operator_activated",
        )
        self.event("state", {"state": "READY", "reason": "operator_activated"}, None, account_id)
        return self.status()

    def deactivate(self, note: str = "") -> dict:
        self.stop()
        row = self._row()
        if row and row.get("account_id") is not None and self.engine.spec.session is not None:
            with self.db.transaction() as conn:
                conn.execute(
                    "DELETE FROM delayed_equity_intents WHERE account_id=?", (row["account_id"],)
                )
        self._save(enabled=0, state="STOPPED", reason="operator_deactivated")
        self.event("state", {"state": "STOPPED", "reason": "operator_deactivated", "note": note})
        return self.status()

    # --- scheduler ---------------------------------------------------------------
    def start(self) -> bool:
        row = self._row()
        if not row or not row["enabled"]:
            return False
        if (row["execution_mode"] or LIVE_MODE) != self.execution_mode:
            self._save(state="BLOCKED", reason="execution_mode_reactivation_required")
            return False
        if self._thread is not None and self._thread.is_alive():
            return True
        self._stop.clear()
        self._save(owner_instance=self.instance_id, heartbeat_at=utc_iso(self.clock.now()))
        self._thread = threading.Thread(
            target=self._loop, name=f"auto-paper-{self.market_id}", daemon=True
        )
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=15)
        self._thread = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                report = self.run_cycle()
                self._errors = 0 if report["state"] != "ERROR" else self._errors + 1
            except Exception:  # never let the thread die silently
                log.exception("auto paper cycle crashed (%s)", self.market_id)
                self._errors += 1
            # Exponential backoff after errors (connection loss etc.), capped.
            wait = self.interval * min(2**self._errors, 16)
            self._stop.wait(wait)

    # --- one cycle ------------------------------------------------------------------
    def run_cycle(self) -> dict:
        if not self._cycle_lock.acquire(blocking=False):
            return {"state": "BLOCKED", "reason": "cycle_busy"}
        try:
            return self._run_cycle()
        finally:
            self._cycle_lock.release()

    def _finish(self, state: str, reason: str, **extra: Any) -> dict:
        now = utc_iso(self.clock.now())
        row = self._row() or {}
        self._save(
            state=state,
            reason=reason[:300],
            heartbeat_at=now,
            last_cycle_at=now,
            cycles=(row.get("cycles") or 0) + 1,
            owner_instance=self.instance_id,
            **extra,
        )
        return {"market_id": self.market_id, "state": state, "reason": reason}

    def _position_mode_blocker(self, account_id: int) -> str | None:
        if self.engine.spec.session is None:
            return None
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT d.order_id FROM auto_paper_trades t LEFT JOIN delayed_equity_executions d "
                "ON d.order_id=t.entry_order_id WHERE t.account_id=? AND t.status='open'",
                (account_id,),
            )
            expected_delayed = self.execution_mode != LIVE_MODE
            if any((row[0] is not None) != expected_delayed for row in rows):
                return "open_position_execution_mode_mismatch"
        return None

    def _run_cycle(self) -> dict:
        row = self._row()
        if not row or not row["enabled"] or row["account_id"] is None:
            return {"market_id": self.market_id, "state": "STOPPED", "reason": "not_activated"}
        if (row["execution_mode"] or LIVE_MODE) != self.execution_mode:
            return self._finish("BLOCKED", "execution_mode_reactivation_required")
        account_id = row["account_id"]
        try:
            account = self.ledger.get_account(account_id)
        except LedgerError:
            return self._finish("BLOCKED", "paper_account_not_found")
        if (
            account["market_id"] != self.market_id
            or account["currency"] != self.engine.spec.quote_currency
        ):
            return self._finish("BLOCKED", "paper_account_identity_mismatch")
        blocker = self.automation.preflight()
        if blocker:
            self.event("no_trade", {"reason": blocker}, None, account_id)
            return self._finish("BLOCKED", blocker)
        if mode_blocker := self._position_mode_blocker(account_id):
            return self._finish("BLOCKED", mode_blocker)
        problems = reconcile(self.db, account_id)
        if problems:
            self.event("reconciliation", {"problems": problems}, None, account_id)
            return self._finish("BLOCKED", "reconciliation_mismatch:" + ",".join(problems))
        try:
            report = self.automation.cycle(self, account_id)
        except Exception as exc:  # recorded, worker keeps its thread
            log.exception("auto paper cycle failed (%s)", self.market_id)
            self.event("error", {"error": type(exc).__name__, "detail": str(exc)[:300]})
            return self._finish("ERROR", f"cycle_exception:{type(exc).__name__}")
        for o in report.outcomes:
            kind = "order" if o.order_id is not None else "no_trade"
            if o.state in ("HOLD", "WARMUP") and o.order_id is None:
                kind = "no_trade"
            self.event(
                kind, {"state": o.state, "reason": o.reason, **o.extra}, o.symbol, account_id
            )
        # Equity mark every cycle: day-start equity and drawdown stay derivable.
        self.ledger.observe_account(account_id)
        extra: dict[str, Any] = {}
        if report.last_price_at is not None:
            extra["last_price_at"] = utc_iso(report.last_price_at)
        if report.last_signal is not None:
            extra["last_signal"] = report.last_signal[:200]
            extra["last_signal_at"] = (
                utc_iso(report.last_signal_at) if report.last_signal_at else None
            )
        return self._finish(report.state, report.reason, **extra)

    # --- status ---------------------------------------------------------------------
    def ai_model(self) -> dict:
        champion = self._champion(self.market_id) if self._champion else None
        if champion is None:
            return {"status": "MODEL_NOT_CONNECTED", "model_id": None}
        # A promoted research champion exists, but no live-inference adapter feeds the
        # worker: it does not filter or size orders (no fake AI indicator).
        return {
            "status": "MODEL_PROMOTED_INFERENCE_NOT_CONNECTED",
            "model_id": champion["model_id"],
        }

    def status(self) -> dict:
        row = self._row() or {"state": "STOPPED", "enabled": 0}
        state = row.get("state") or "STOPPED"
        reason = row.get("reason")
        heartbeat = row.get("heartbeat_at")
        if row.get("enabled") and heartbeat is not None and state not in ("STOPPED", "BLOCKED"):
            stale = self.clock.now() - datetime.fromisoformat(heartbeat) > timedelta(
                seconds=max(self.interval * 20, 120)
            )
            if not self.running and stale:
                # Activated, ran before, but no live scheduler and no recent cycle.
                state, reason = "ERROR", "worker_heartbeat_stale"
        if not row.get("enabled"):
            state = "STOPPED"
        return {
            "market_id": self.market_id,
            "strategy": self.automation.strategy_id,
            "execution_mode": self.execution_mode,
            "enabled": bool(row.get("enabled")),
            "thread_alive": self.running,
            "account_id": row.get("account_id"),
            "state": state,
            "reason": reason,
            "heartbeat_at": heartbeat,
            "last_cycle_at": row.get("last_cycle_at"),
            "last_price_at": row.get("last_price_at"),
            "last_signal": row.get("last_signal"),
            "last_signal_at": row.get("last_signal_at"),
            "cycles": row.get("cycles") or 0,
            "approved_at": row.get("approved_at"),
            "interval_seconds": self.interval,
            "ai_model": self.ai_model(),
            "real_orders_allowed": False,
        }

    def events(self, limit: int = 50) -> list[dict]:
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM auto_paper_events WHERE market_id=? ORDER BY id DESC LIMIT ?",
                (self.market_id, limit),
            ).fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item["detail"] = json.loads(item["detail"])
            out.append(item)
        return out


def _floor(value: Decimal, step: Decimal) -> Decimal:
    if step <= 0:
        return value
    return (value / step).to_integral_value(rounding=ROUND_DOWN) * step


class QuoteDrivenAutomation:
    """Generic signal + live quote automation (equities, Binance via ETRE signals)."""

    def __init__(
        self,
        engine: MarketEngine,
        signals: SignalSource,
        provider: QuoteProvider | None,
        *,
        provider_blocker: Callable[[], str | None] | None = None,
        funding: Any | None = None,
        max_entry_notional: Decimal | None = None,
    ) -> None:
        self.engine = engine
        self.market_id = engine.id
        self.signals = signals
        self.strategy_id = signals.strategy_id
        self.provider = provider
        self._provider_blocker = provider_blocker
        self._funding = funding
        self._max_entry = max_entry_notional

    def blockers(self) -> list[str]:
        """Every missing link of the execution chain (empty = complete)."""
        out = []
        if self.provider is None:
            out.append("execution_quote_source_not_configured")
        elif self._provider_blocker is not None and (b := self._provider_blocker()):
            out.append(b)
        if b := self.signals.preflight():
            out.append(b)
        return out

    def preflight(self) -> str | None:
        found = self.blockers()
        return found[0] if found else None

    def _quote(self, symbol: str, side: str, qty: Decimal, clock: Clock) -> ExecutionQuote:
        assert self.provider is not None
        q = self.provider.quote(symbol, side)
        check_quote_source(self.provider, q)
        validate_quote(q, self.market_id, symbol, side, qty, clock.now())
        return q

    @staticmethod
    def _exit_reason(trade: dict, price: Decimal, sig: Signal) -> str | None:
        long = trade["direction"] == "long"
        stop, take = Decimal(trade["stop_price"]), Decimal(trade["take_price"])
        if (long and price <= stop) or (not long and price >= stop):
            initial = trade.get("initial_stop_price")
            moved = initial is not None and Decimal(initial) != stop
            return "TRAILING_STOP" if moved else "STOP_LOSS"
        if (long and price >= take) or (not long and price <= take):
            return "TAKE_PROFIT"
        if sig.direction == "flat" or (sig.direction == ("short" if long else "long")):
            return "SIGNAL_EXIT"
        return None

    def _settle_funding(self, worker: AutoPaperWorker, account_id: int, trade: dict) -> None:
        if self._funding is None:
            return
        since = datetime.fromisoformat(trade["opened_at"])
        with worker.db.connection() as conn:
            row = conn.execute(
                "SELECT MAX(funding_time) FROM paper_funding WHERE account_id=? AND symbol=?",
                (account_id, trade["symbol"]),
            ).fetchone()
        if row[0]:
            since = max(since, datetime.fromisoformat(row[0]))
        try:
            settlements = self._funding.settlements(trade["symbol"], since)
        except DataSourceError as exc:
            worker.event("funding", {"status": "UNAVAILABLE", "reason": str(exc)}, trade["symbol"])
            return
        for at, rate, mark in settlements:
            if at > worker.clock.now():
                continue
            worker.ledger.apply_funding(
                account_id, self.engine, trade["symbol"], rate, mark, at, self._funding.source_id
            )

    def cycle(self, worker: AutoPaperWorker, account_id: int) -> CycleReport:
        now = worker.clock.now()
        session_open, session_reason = self.engine.session_status(now)
        limits = worker.risk.get_limits(self.market_id)
        kill = worker.risk.kill_switch_active()
        outcomes: list[SymbolOutcome] = []
        last_price_at: datetime | None = None
        last_signal: str | None = None
        last_signal_at: datetime | None = None
        held = {t["symbol"]: t for t in open_trades(worker.db, account_id)}
        model = worker.ai_model()

        # 1) Manage open positions first: mark, funding, SL/TP/signal exits.
        for symbol, trade in held.items():
            if not session_open:
                outcomes.append(SymbolOutcome(symbol, "HOLD", f"session_{session_reason}"))
                continue
            qty = Decimal(trade["quantity"])
            close_side = "sell" if trade["direction"] == "long" else "buy"
            try:
                q = self._quote(symbol, close_side, qty, worker.clock)
            except DataSourceError as exc:
                outcomes.append(SymbolOutcome(symbol, "DATA_STALE", str(exc)))
                continue
            last_price_at = max(filter(None, (last_price_at, q.observed_at)))
            worker.ledger.mark_position(self.engine, q)
            trade = track_excursion(worker.db, trade, q.price)
            self._settle_funding(worker, account_id, trade)
            sig = self.signals.signal(symbol, now)
            reason = self._exit_reason(trade, q.price, sig)
            if reason is None:
                outcomes.append(SymbolOutcome(symbol, "AUTO_PAPER_RUNNING", "position_managed"))
                continue
            order = OrderRequest(symbol, close_side, qty, q.price, q.source_id)
            try:
                result = worker.ledger.place_automated_order(
                    account_id,
                    self.engine,
                    order,
                    quote=q,
                    client_key=f"exit:{trade['id']}",
                    after_fill=close_trade_hook(trade["id"], reason),
                )
            except (DataSourceError, LedgerError, OrderValidationError) as exc:
                outcomes.append(SymbolOutcome(symbol, "BLOCKED", f"exit_failed:{exc}"))
                continue
            state = "AUTO_PAPER_RUNNING" if result.status == "filled" else "RISK_STOP"
            outcomes.append(
                SymbolOutcome(
                    symbol,
                    state,
                    f"exit_{reason.lower()}_{result.status}",
                    result.order_id,
                    {"risk_reasons": list(result.decision.reasons), "price": str(q.price)},
                )
            )

        # 2) New entries.
        for symbol in self.signals.universe():
            if symbol in held:
                continue
            if not session_open:
                # Closed session / holiday / early close: no new risk, nothing to price.
                outcomes.append(SymbolOutcome(symbol, "HOLD", f"session_{session_reason}"))
                continue
            sig = self.signals.signal(symbol, now)
            last_signal = f"{symbol}:{sig.direction}:{sig.reason}"
            last_signal_at = sig.signal_at or last_signal_at
            if sig.direction in ("hold", "flat"):
                state = "WARMUP" if sig.warmup else ("DATA_STALE" if sig.stale else "HOLD")
                outcomes.append(SymbolOutcome(symbol, state, sig.reason))
                continue
            if kill:
                outcomes.append(SymbolOutcome(symbol, "RISK_STOP", "kill_switch_active"))
                continue
            if not limits.trading_enabled:
                outcomes.append(SymbolOutcome(symbol, "RISK_STOP", "market_trading_disabled"))
                continue
            if sig.direction == "short" and not (
                limits.allow_short and self.engine.spec.supports_short
            ):
                outcomes.append(SymbolOutcome(symbol, "HOLD", "short_selling_not_allowed"))
                continue
            side = "buy" if sig.direction == "long" else "sell"
            try:
                probe = self._quote(symbol, side, Decimal(0), worker.clock)
            except DataSourceError as exc:
                outcomes.append(SymbolOutcome(symbol, "DATA_STALE", str(exc)))
                continue
            last_price_at = max(filter(None, (last_price_at, probe.observed_at)))
            account = worker.ledger.get_account(account_id)
            qty = size_position(
                self.engine,
                account,
                limits,
                sig,
                probe.price,
                probe.available_quantity,
                self._max_entry,
            )
            if qty < self.engine.spec.min_quantity:
                outcomes.append(SymbolOutcome(symbol, "HOLD", "position_size_below_minimum"))
                continue
            price = probe.price
            if sig.direction == "long":
                stop, take = price * (1 - sig.stop_pct), price * (1 + sig.take_pct)
            else:
                stop, take = price * (1 + sig.stop_pct), price * (1 - sig.take_pct)
            assert sig.signal_at is not None
            key = f"entry:{self.market_id}:{symbol}:{sig.direction}:{utc_iso(sig.signal_at)}"
            order = OrderRequest(symbol, side, qty, price, probe.source_id)
            try:
                result = worker.ledger.place_automated_order(
                    account_id,
                    self.engine,
                    order,
                    quote=probe,
                    client_key=key,
                    after_fill=open_trade_hook(
                        strategy_id=self.strategy_id,
                        model_id=None,  # no live model inference connected
                        regime=sig.regime,
                        stop_price=stop,
                        take_price=take,
                        entry_reason=sig.reason,
                        trail_pct=sig.trail_pct,
                        signal_score=sig.score,
                        model_version=None,  # no live model inference connected
                        # Equity at risk if the initial stop fills (before costs).
                        risk_pct=(
                            qty * price * sig.stop_pct / Decimal(account["equity"]) * 100
                        ).quantize(Decimal("0.0001"))
                        if Decimal(account["equity"]) > 0
                        else None,
                    ),
                )
            except (DataSourceError, LedgerError, OrderValidationError, ValueError) as exc:
                outcomes.append(SymbolOutcome(symbol, "BLOCKED", f"entry_failed:{exc}"))
                continue
            if result.status == "filled":
                if "duplicate_key" in result.decision.reasons:
                    outcomes.append(SymbolOutcome(symbol, "HOLD", "signal_already_executed"))
                else:
                    outcomes.append(
                        SymbolOutcome(
                            symbol,
                            "AUTO_PAPER_RUNNING",
                            f"entry_{sig.direction}_filled",
                            result.order_id,
                            {"price": str(price), "quantity": str(qty), "ai": model["status"]},
                        )
                    )
            else:
                reasons = set(result.decision.reasons)
                state = "RISK_STOP" if reasons & RISK_STOP_REASONS else "HOLD"
                if "stale_position_marks" in reasons or "stale_market_marks" in reasons:
                    state = "DATA_STALE"
                outcomes.append(
                    SymbolOutcome(
                        symbol,
                        state,
                        "risk_rejected:" + ",".join(result.decision.reasons),
                        result.order_id,
                    )
                )
        state, reason = _aggregate(outcomes, "no_symbols")
        return CycleReport(state, reason, outcomes, last_price_at, last_signal, last_signal_at)


def size_position(
    engine: MarketEngine,
    account: dict,
    limits: Any,
    sig: Signal,
    price: Decimal,
    available_quantity: Decimal,
    max_entry: Decimal | None = None,
) -> Decimal:
    """Risk-sized: a stop-out loses at most RISK_PER_TRADE of equity (plus costs)."""
    equity = Decimal(account["equity"])
    fee_rate = Decimal(account["fee_bps"]) / Decimal(10000)
    if equity <= 0:
        return Decimal(0)
    notional = equity * RISK_PER_TRADE / sig.stop_pct
    leverage = sig.leverage
    if engine.spec.max_leverage > 1:
        from alodbe.markets.binance_trend import safe_leverage

        # The stop must trigger well before an isolated-margin liquidation would.
        leverage = safe_leverage(sig.stop_pct, min(leverage, engine.spec.max_leverage))
        if leverage < 1:
            return Decimal(0)
    notional = min(notional, equity * leverage, limits.max_order_notional)
    if max_entry is not None:
        notional = min(notional, max_entry)
    if engine.spec.max_leverage <= 1:  # spot: cash only
        notional = min(notional, Decimal(account["cash"]) / (1 + fee_rate))
    qty = notional / (price * (1 + fee_rate))
    qty = min(qty, available_quantity)
    return _floor(qty, engine.spec.quantity_step)


__all__ = [
    "STATES",
    "ActivationBlocked",
    "AutoPaperWorker",
    "CycleReport",
    "MarketAutomation",
    "QuoteDrivenAutomation",
    "SymbolOutcome",
]
