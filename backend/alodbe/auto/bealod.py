"""BEALOD auto-paper adapter around the existing, unchanged SMA3/5 paper cycle."""

from __future__ import annotations

from datetime import datetime

from alodbe.auto.worker import AutoPaperWorker, CycleReport, SymbolOutcome, _aggregate
from alodbe.markets.bealod_paper import BealodPaperCycle, SizedPoolQuoteProvider
from alodbe.markets.bealod_shadow import BealodShadow
from alodbe.markets.bealod_strategy import STRATEGY_ID

_STATE = {
    "FILLED": "AUTO_PAPER_RUNNING",
    "REJECTED": "RISK_STOP",
    "HOLD": "HOLD",
    "BLOCKED": "BLOCKED",
}


class BealodAutomation:
    market_id = "bealod_solana"
    strategy_id = STRATEGY_ID

    def __init__(
        self,
        shadow: BealodShadow,
        provider: SizedPoolQuoteProvider | None,
        cycle_factory,
        provider_blocker=None,
    ) -> None:
        self._shadow = shadow
        self._provider = provider
        self._factory = cycle_factory  # (account_id, provider) -> BealodPaperCycle
        self._provider_blocker = provider_blocker
        self._cycles: dict[int, BealodPaperCycle] = {}

    def set_provider(self, provider: SizedPoolQuoteProvider | None) -> None:
        """Register the approved sized-quote adapter (new cycles use it)."""
        self._provider = provider
        self._cycles.clear()

    def blockers(self) -> list[str]:
        status = self._shadow.status()
        out = []
        if not status["source_configured"]:
            out.append("bealod_observation_source_not_approved")
        elif not status["watches"]:
            out.append("bealod_watchlist_empty")
        elif status["auto_scan_requested"] and not status["worker_running"]:
            out.append("bealod_observation_scan_not_running")
        if self._provider is None:
            out.append("bealod_size_quote_provider_not_configured")
        elif self._provider_blocker is not None and (b := self._provider_blocker()):
            out.append(b)
        return out

    def preflight(self) -> str | None:
        found = self.blockers()
        return found[0] if found else None

    def cycle(self, worker: AutoPaperWorker, account_id: int) -> CycleReport:
        cycle = self._cycles.get(account_id)
        if cycle is None:
            cycle = self._cycles[account_id] = self._factory(account_id, self._provider)
        outcomes: list[SymbolOutcome] = []
        last_price_at: datetime | None = None
        for mark in cycle.mark_positions():
            if mark["status"] == "MARKED":
                last_price_at = max(filter(None, (last_price_at, mark["at"])))
            else:
                outcomes.append(SymbolOutcome(mark["mint"], "DATA_STALE", mark["reason"]))
        result = cycle.run_once()
        if result["status"] != "EVALUATED":
            return CycleReport("BLOCKED", result.get("reason", "bealod_cycle_blocked"), outcomes)
        last_signal = None
        for r in result["results"]:
            reason = r.get("reason", "")
            state = _STATE.get(r["status"], "BLOCKED")
            if state == "HOLD" and reason in ("NO_FRESH_LONG_SIGNAL",):
                state = "HOLD"
            if "stale" in reason.lower() or "unavailable" in reason.lower():
                state = "DATA_STALE"
            if reason == "duplicate_bealod_paper_intent":
                state = "HOLD"  # this signal was already executed (idempotent restart)
            if r["status"] == "REJECTED" and not set(r.get("risk_reasons", ())) & {
                "kill_switch_active",
                "market_trading_disabled",
                "max_daily_loss_reached",
                "max_drawdown_reached",
                "day_start_equity_unknown",
            }:
                state = "HOLD"
            outcomes.append(
                SymbolOutcome(
                    r["mint"],
                    state,
                    reason + (":" + ",".join(r["risk_reasons"]) if r.get("risk_reasons") else ""),
                    r.get("order_id"),
                )
            )
            last_signal = f"{r['mint']}:{r['status']}:{reason}"
        # Warm-up: fewer than six observations for every watch.
        report = self._shadow.status()
        if outcomes and all(o.state == "HOLD" for o in outcomes):
            if all(w["decision"]["reason"] == "WARMUP" for w in report["watches"]):
                for o in outcomes:
                    o.state = "WARMUP"
        state, reason = _aggregate(outcomes, "no_watches")
        return CycleReport(state, reason, outcomes, last_price_at, last_signal, None)


__all__ = ["BealodAutomation"]
