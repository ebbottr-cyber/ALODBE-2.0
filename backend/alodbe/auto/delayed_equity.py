"""Causal delayed equity execution through the existing Paper ledger."""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal

from alodbe.auto.signals import Signal, SignalSource
from alodbe.auto.trades import close_trade_hook, open_trade_hook, open_trades, track_excursion
from alodbe.auto.worker import (
    RISK_STOP_REASONS,
    AutoPaperWorker,
    CycleReport,
    QuoteDrivenAutomation,
    SymbolOutcome,
    _aggregate,
    size_position,
)
from alodbe.core.clock import utc_iso
from alodbe.data.base import DataSourceError
from alodbe.data.delayed_equity import (
    BAR,
    MAX_DELIVERY_DELAY,
    MAX_MARKET_DELAY,
    MAX_PROCESS_DELAY,
    MODE,
    DelayedEquityFeed,
    DelayedObservation,
    next_bar_open,
)
from alodbe.markets.base import MarketEngine, OrderRequest, OrderValidationError
from alodbe.paper.ledger import LedgerError


class DelayedEquityAutomation:
    execution_mode = MODE

    def __init__(
        self,
        engine: MarketEngine,
        signals: SignalSource,
        provider: DelayedEquityFeed,
    ) -> None:
        self.engine = engine
        self.market_id = engine.id
        self.signals = signals
        self.provider = provider
        self.strategy_id = signals.strategy_id

    def blockers(self) -> list[str]:
        return [blocker for blocker in (self.signals.preflight(), self.provider.check()) if blocker]

    def preflight(self) -> str | None:
        blockers = self.blockers()
        return blockers[0] if blockers else None

    def cycle(self, worker: AutoPaperWorker, account_id: int) -> CycleReport:
        now = worker.clock.now()
        if not self.engine.is_session_open(now):
            return CycleReport("HOLD", "delayed_session_closed", [])
        try:
            observations = self.provider.observations()
        except DataSourceError as exc:
            return CycleReport("DATA_STALE", str(exc), [])

        held = {trade["symbol"]: trade for trade in open_trades(worker.db, account_id)}
        with worker.db.connection() as conn:
            intents = {
                row["symbol"]: dict(row)
                for row in conn.execute(
                    "SELECT * FROM delayed_equity_intents WHERE account_id=?", (account_id,)
                )
            }
        outcomes: list[SymbolOutcome] = []
        last_price_at = last_signal_at = last_signal = None
        for symbol in dict.fromkeys((*held, *self.signals.universe())):
            trade = held.get(symbol)
            bars = observations.get(symbol, ())
            pending = intents.get(symbol)
            try:
                signal = self.signals.signal(symbol, now)
                last_signal = f"{symbol}:{signal.direction}:{signal.reason}"
                last_signal_at = signal.signal_at or last_signal_at
                if bars:
                    latest = bars[-1]
                    latest.validate(self.engine, symbol, now)
                    last_price_at = max(filter(None, (last_price_at, latest.observed_at)))
                    if (
                        not pending
                        and trade
                        and worker.ledger.mark_delayed_position(account_id, self.engine, latest)
                    ):
                        trade = track_excursion(worker.db, trade, latest.close_price)
                if pending:
                    result = self._execute(worker, account_id, pending, bars, trade, signal)
                else:
                    result = self._queue(worker, account_id, bars, trade, signal, now)
                outcomes.append(result)
            except (DataSourceError, LedgerError, OrderValidationError) as exc:
                outcomes.append(SymbolOutcome(symbol, "DATA_STALE", str(exc)))
        state, reason = _aggregate(outcomes, "no_symbols")
        return CycleReport(state, reason, outcomes, last_price_at, last_signal, last_signal_at)

    def _queue(
        self,
        worker: AutoPaperWorker,
        account_id: int,
        bars: tuple[DelayedObservation, ...],
        trade: dict | None,
        signal: Signal,
        now: datetime,
    ) -> SymbolOutcome:
        symbol = signal.symbol
        if not bars:
            return SymbolOutcome(symbol, "DATA_STALE", "delayed_observations_missing")
        if trade:
            reason = QuoteDrivenAutomation._exit_reason(trade, bars[-1].close_price, signal)
            if reason is None:
                return SymbolOutcome(symbol, "AUTO_PAPER_RUNNING", "delayed_position_managed")
            side, key, trade_id = "sell", f"delayed:exit:{trade['id']}", trade["id"]
        else:
            if signal.direction != "long" or signal.signal_at is None or signal.signal_at > now:
                state = "WARMUP" if signal.warmup else ("DATA_STALE" if signal.stale else "HOLD")
                return SymbolOutcome(symbol, state, signal.reason)
            if worker.risk.kill_switch_active():
                return SymbolOutcome(symbol, "RISK_STOP", "kill_switch_active")
            if not worker.risk.get_limits(self.market_id).trading_enabled:
                return SymbolOutcome(symbol, "RISK_STOP", "market_trading_disabled")
            reason, side, trade_id = signal.reason, "buy", None
            key = f"delayed:entry:{symbol}:{utc_iso(signal.signal_at)}"
            if worker.ledger.order_by_client_key(account_id, key) is not None:
                return SymbolOutcome(symbol, "HOLD", "signal_already_executed")
        generated = worker.clock.now()
        target = next_bar_open(generated)
        if not self.engine.is_session_open(target + BAR):
            return SymbolOutcome(symbol, "HOLD", "delayed_next_bar_outside_session")
        context = {
            "regime": signal.regime,
            "stop_pct": str(signal.stop_pct),
            "take_pct": str(signal.take_pct),
            "trail_pct": str(signal.trail_pct) if signal.trail_pct is not None else None,
            "score": str(signal.score) if signal.score is not None else None,
            "strategy_at": utc_iso(signal.signal_at) if signal.signal_at is not None else None,
        }
        with worker.db.transaction() as conn:
            conn.execute(
                "INSERT INTO delayed_equity_intents VALUES(?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(account_id,symbol) DO NOTHING",
                (
                    account_id,
                    symbol,
                    key,
                    utc_iso(generated),
                    utc_iso(target),
                    side,
                    reason,
                    trade_id,
                    json.dumps(context),
                ),
            )
        return SymbolOutcome(symbol, "HOLD", "delayed_intent_waiting_for_next_bar")

    def _execute(
        self,
        worker: AutoPaperWorker,
        account_id: int,
        pending: dict,
        bars: tuple[DelayedObservation, ...],
        trade: dict | None,
        signal: Signal,
    ) -> SymbolOutcome:
        symbol, side = pending["symbol"], pending["side"]
        target = datetime.fromisoformat(pending["target_open_at"])
        expires = target + BAR + MAX_MARKET_DELAY + MAX_DELIVERY_DELAY + MAX_PROCESS_DELAY
        context = json.loads(pending["signal_context"])
        signal_changed = side == "buy" and (
            signal.direction != "long"
            or signal.signal_at is None
            or utc_iso(signal.signal_at) != context["strategy_at"]
        )
        if (trade and side == "buy") or (
            side == "sell" and (trade is None or trade["id"] != pending["trade_id"])
        ):
            return self._discard(worker, account_id, pending, "delayed_intent_position_changed")
        if signal_changed:
            return self._discard(worker, account_id, pending, "delayed_intent_signal_changed")
        if worker.clock.now() > expires:
            return self._discard(worker, account_id, pending, "delayed_intent_expired")
        obs = next((bar for bar in bars if bar.opened_at == target), None)
        if obs is None:
            if bars and bars[-1].opened_at > target:
                return self._discard(worker, account_id, pending, "delayed_target_bar_missing")
            return SymbolOutcome(symbol, "HOLD", "delayed_intent_waiting_for_next_bar")
        obs.validate(self.engine, symbol, worker.clock.now())
        price = obs.simulated_price(side)
        if trade:
            qty = Decimal(trade["quantity"])
            hook = close_trade_hook(trade["id"], pending["reason"])
        else:
            stop_pct = Decimal(context["stop_pct"])
            take_pct = Decimal(context["take_pct"])
            account = worker.ledger.get_account(account_id)
            qty = size_position(
                self.engine,
                account,
                worker.risk.get_limits(self.market_id),
                Signal(symbol, "long", pending["reason"], signal.signal_at, stop_pct=stop_pct),
                price,
                obs.max_quantity,
            )
            if qty < self.engine.spec.min_quantity:
                return self._discard(worker, account_id, pending, "position_size_below_minimum")
            score, trail = context["score"], context["trail_pct"]
            hook = open_trade_hook(
                strategy_id=self.strategy_id,
                model_id=None,
                regime=context["regime"],
                stop_price=price * (1 - stop_pct),
                take_price=price * (1 + take_pct),
                entry_reason=pending["reason"],
                trail_pct=Decimal(trail) if trail is not None else None,
                signal_score=Decimal(score) if score is not None else None,
                risk_pct=(qty * price * stop_pct / Decimal(account["equity"]) * 100).quantize(
                    Decimal("0.0001")
                ),
            )
        if qty > obs.max_quantity:
            return self._discard(worker, account_id, pending, "delayed_volume_cap_exceeded")
        order = OrderRequest(symbol, side, qty, price, f"{MODE}:{obs.source_id}")
        result = worker.ledger.place_delayed_order(
            account_id,
            self.engine,
            order,
            obs,
            pending["client_key"],
            hook,
        )
        if result.status != "filled":
            self._discard(worker, account_id, pending, "delayed_risk_rejected")
            state = "RISK_STOP" if set(result.decision.reasons) & RISK_STOP_REASONS else "HOLD"
            return SymbolOutcome(symbol, state, ",".join(result.decision.reasons), result.order_id)
        return SymbolOutcome(
            symbol,
            "AUTO_PAPER_RUNNING",
            "delayed_paper_filled",
            result.order_id,
            {"execution_mode": MODE, "observed_at": utc_iso(obs.observed_at), "price": str(price)},
        )

    @staticmethod
    def _discard(
        worker: AutoPaperWorker, account_id: int, pending: dict, reason: str
    ) -> SymbolOutcome:
        with worker.db.transaction() as conn:
            conn.execute(
                "DELETE FROM delayed_equity_intents WHERE account_id=? AND symbol=? "
                "AND client_key=?",
                (account_id, pending["symbol"], pending["client_key"]),
            )
        return SymbolOutcome(pending["symbol"], "HOLD", reason)
