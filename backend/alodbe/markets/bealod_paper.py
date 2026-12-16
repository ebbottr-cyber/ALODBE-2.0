"""BEALOD paper cycle: shadow signals plus trusted exact-size USD quotes.

No network provider is registered here. The runtime must explicitly supply an
approved quote-only adapter and a user-created USD paper account. This module
does not create wallets, send orders or synthesize market data.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import timedelta
from decimal import Decimal
from typing import Protocol

from alodbe.core.clock import Clock
from alodbe.core.db import Database
from alodbe.data.base import DataSourceError
from alodbe.markets.base import MarketEngine, OrderValidationError
from alodbe.markets.bealod_intents import BealodPaperIntent, SizedPoolQuote, entry_intent_key
from alodbe.markets.bealod_scanner import REAL_TRADE_LIMITS
from alodbe.markets.bealod_shadow import BealodShadow, Watch
from alodbe.markets.bealod_strategy import (
    LEGACY_BUDGET_USD,
    LEGACY_FEE,
    LEGACY_SLIPPAGE,
    LEGACY_STOP_LOSS,
    LEGACY_TAKE_PROFIT,
    MAX_OBSERVATION_AGE,
    MAX_OPEN_POSITIONS,
    STRATEGY_ID,
    ObservationDecision,
)
from alodbe.paper.ledger import LedgerError, PaperLedger


class SizedPoolQuoteProvider(Protocol):
    """Adapter returns a pool-specific average quote for an exact token size."""

    source_id: str

    def buy_quote(self, watch: Watch, max_notional_usd: Decimal) -> SizedPoolQuote: ...

    def sell_quote(self, watch: Watch, quantity: Decimal) -> SizedPoolQuote: ...


class BealodPaperCycle:
    def __init__(
        self,
        ledger: PaperLedger,
        engine: MarketEngine,
        clock: Clock,
        shadow: BealodShadow,
        account_id: int,
        provider: SizedPoolQuoteProvider | None = None,
        trades_db: Database | None = None,
        entry_check: Callable[[Watch], None] | None = None,
    ) -> None:
        if engine.id != "bealod_solana" or engine.spec.quote_currency != "USD":
            raise ValueError("bealod_engine_identity_mismatch")
        # With a database, fills also write the auto trade + Academy rows atomically.
        self._trades_db = trades_db
        self._entry_check = entry_check
        self._ledger = ledger
        self._engine = engine
        self._clock = clock
        self._shadow = shadow
        self._account_id = account_id
        self._provider = provider
        self._lock = threading.Lock()

    def _signal_fresh(self, decision: ObservationDecision) -> bool:
        signal_at = decision.signal_at
        observed_at = decision.observed_at
        if signal_at is None or observed_at is None or decision.executable:
            return False
        if signal_at.utcoffset() is None or observed_at.utcoffset() is None:
            return False
        if not timedelta(seconds=30) <= observed_at - signal_at <= timedelta(seconds=360):
            return False
        return timedelta(0) <= self._clock.now() - observed_at <= MAX_OBSERVATION_AGE

    def _checked_quote(self, watch: Watch, side: str, quote: SizedPoolQuote) -> SizedPoolQuote:
        provider = self._provider
        if (
            provider is None
            or quote.source_id != provider.source_id
            or (quote.mint, quote.pair_address, quote.quote_mint) != watch.key
            or quote.side != side
        ):
            raise DataSourceError("bealod_provider_quote_identity_mismatch")
        return quote

    def _step(self, watch: Watch, decision: ObservationDecision) -> dict:
        provider = self._provider
        if provider is None:
            return {"status": "BLOCKED", "reason": "SIZE_QUOTE_PROVIDER_NOT_CONFIGURED"}
        account = self._ledger.get_account(self._account_id)
        if (
            account["market_id"] != self._engine.id
            or account["currency"] != "USD"
            or Decimal(account["fee_bps"]) != LEGACY_FEE * 10000
        ):
            return {"status": "BLOCKED", "reason": "BEALOD_ACCOUNT_CONFIGURATION_MISMATCH"}
        positions = {
            p["symbol"]: p
            for p in self._ledger.positions(self._account_id)
            if Decimal(p["quantity"]) != 0
        }
        position = positions.get(watch.mint)
        fresh = self._signal_fresh(decision)
        if position is None:
            if not fresh or decision.state != "LONG_BIAS":
                return {"status": "HOLD", "reason": "NO_FRESH_LONG_SIGNAL"}
            if len(positions) >= MAX_OPEN_POSITIONS:
                return {"status": "HOLD", "reason": "MAX_OPEN_POSITIONS"}
            if self._trades_db is not None and decision.signal_at is not None:
                with self._trades_db.connection() as conn:
                    seen = conn.execute(
                        "SELECT 1 FROM bealod_paper_intents WHERE account_id=? AND intent_key=?",
                        (self._account_id, entry_intent_key(watch.mint, decision.signal_at)),
                    ).fetchone()
                if seen is not None:
                    return {"status": "HOLD", "reason": "SIGNAL_ALREADY_EVALUATED"}
            if self._entry_check is not None:
                self._entry_check(watch)
            budget = LEGACY_BUDGET_USD / ((1 + LEGACY_FEE) * (1 + LEGACY_SLIPPAGE))
            q = self._checked_quote(watch, "buy", provider.buy_quote(watch, budget))
            intent = BealodPaperIntent(q, Decimal(0), decision.signal_at, "LONG_BIAS")
            if self._entry_check is not None:
                sell = self._checked_quote(watch, "sell", provider.sell_quote(watch, q.quantity))
                now = self._clock.now()
                intent.validate(now)
                BealodPaperIntent(sell, q.quantity, None, "FLAT_BIAS").validate(now)
                spent = q.paper_price() * (1 + LEGACY_FEE)
                recovered = sell.paper_price() * (1 - LEGACY_FEE)
                if 1 - recovered / spent > REAL_TRADE_LIMITS.max_round_trip_loss:
                    raise DataSourceError("bealod_round_trip_cost_too_high")
        else:
            qty = Decimal(position["quantity"])
            if qty <= 0:
                return {"status": "BLOCKED", "reason": "UNEXPECTED_NON_LONG_POSITION"}
            q = self._checked_quote(watch, "sell", provider.sell_quote(watch, qty))
            # Validate the exact exit size and quote age before calculating P/L.
            BealodPaperIntent(q, qty, None, "FLAT_BIAS").validate(self._clock.now())
            change = q.paper_price() / Decimal(position["avg_price"]) - 1
            if change >= LEGACY_TAKE_PROFIT:
                reason = "TAKE_PROFIT"
            elif change <= -LEGACY_STOP_LOSS:
                reason = "STOP_LOSS"
            elif fresh and decision.state == "FLAT_BIAS":
                reason = "FLAT_BIAS"
            else:
                return {"status": "HOLD", "reason": "NO_EXIT_TRIGGER"}
            intent = BealodPaperIntent(q, qty, None, reason)
        if intent.quote.side == "buy" and not self._signal_fresh(decision):
            return {"status": "HOLD", "reason": "SIGNAL_EXPIRED_DURING_QUOTE"}
        result = self._ledger.place_bealod_order(
            self._account_id, self._engine, intent, after_fill=self._hook(intent)
        )
        return {
            "status": result.status.upper(),
            "reason": intent.reason,
            "order_id": result.order_id,
            "fill_id": result.fill_id,
            "risk_reasons": list(result.decision.reasons),
        }

    def _hook(self, intent: BealodPaperIntent):
        if self._trades_db is None:
            return None
        from alodbe.auto.trades import close_trade_hook, open_trade_hook

        q = intent.quote
        if q.side == "buy":
            price = q.paper_price()
            return open_trade_hook(
                strategy_id=STRATEGY_ID,
                model_id=None,
                regime=None,
                stop_price=price * (1 - LEGACY_STOP_LOSS),
                take_price=price * (1 + LEGACY_TAKE_PROFIT),
                entry_reason=intent.reason,
            )
        with self._trades_db.connection() as conn:
            row = conn.execute(
                "SELECT id FROM auto_paper_trades WHERE account_id=? AND symbol=? "
                "AND status='open'",
                (self._account_id, q.mint),
            ).fetchone()
        if row is None:
            raise DataSourceError("bealod_open_trade_record_missing")
        return close_trade_hook(row["id"], intent.reason)

    def mark_positions(self) -> list[dict]:
        """Mark each held mint at the exact-size *sell* quote (what an exit would get)."""
        out: list[dict] = []
        provider = self._provider
        if provider is None:
            return out
        report = self._shadow.status()
        watches = {
            row["mint"]: Watch(row["mint"], row["pair_address"], row["quote_mint"])
            for row in report["watches"]
        }
        for p in self._ledger.positions(self._account_id):
            qty = Decimal(p["quantity"])
            if qty <= 0 or p["symbol"] not in watches:
                continue
            watch = watches[p["symbol"]]
            try:
                q = self._checked_quote(watch, "sell", provider.sell_quote(watch, qty))
                _, execution = BealodPaperIntent(q, qty, None, "FLAT_BIAS").validate(
                    self._clock.now()
                )
                self._ledger.mark_position(self._engine, execution)
                out.append({"mint": watch.mint, "status": "MARKED", "at": q.observed_at})
            except (DataSourceError, LedgerError) as exc:
                out.append({"mint": watch.mint, "status": "DATA_STALE", "reason": str(exc)})
        return out

    def run_once(self) -> dict:
        base = {"mode": "paper", "real_orders_allowed": False, "results": []}
        if self._provider is None:
            return {**base, "status": "BLOCKED", "reason": "SIZE_QUOTE_PROVIDER_NOT_CONFIGURED"}
        if not self._lock.acquire(blocking=False):
            return {**base, "status": "BLOCKED", "reason": "CYCLE_BUSY"}
        try:
            report = self._shadow.status()
            try:
                account = self._ledger.get_account(self._account_id)
                if account["market_id"] != self._engine.id or account["currency"] != "USD":
                    return {**base, "status": "BLOCKED", "reason": "ACCOUNT_IDENTITY_MISMATCH"}
                held = {
                    p["symbol"]
                    for p in self._ledger.positions(self._account_id)
                    if Decimal(p["quantity"]) != 0
                }
            except LedgerError:
                return {**base, "status": "BLOCKED", "reason": "PAPER_ACCOUNT_NOT_FOUND"}
            watched = {row["mint"] for row in report["watches"]}
            results = [
                {"mint": mint, "status": "BLOCKED", "reason": "OPEN_POSITION_NOT_WATCHED"}
                for mint in sorted(held - watched)
            ]
            # Manage existing positions before evaluating new entries.
            for row in sorted(report["watches"], key=lambda r: r["mint"] not in held):
                watch = Watch(row["mint"], row["pair_address"], row["quote_mint"])
                decision = ObservationDecision(**row["decision"])
                try:
                    outcome = self._step(watch, decision)
                except (DataSourceError, LedgerError, OrderValidationError) as exc:
                    outcome = {"status": "BLOCKED", "reason": str(exc)}
                results.append({"mint": watch.mint, **outcome})
            return {**base, "status": "EVALUATED", "results": results}
        finally:
            self._lock.release()
