"""Honest per-market automatic Paper status. Nothing here starts or claims a running bot.

Automatic Paper trading needs, per market: a server-owned fresh execution quote source,
a strategy wired to a scheduler, and the central risk path. Each missing link is listed
as a blocker; a market is ``RUNNING`` only if no blocker remains (none does today).
"""

from __future__ import annotations

from typing import Any

from alodbe.markets.base import AssetClass, MarketEngine

STRATEGIES = {
    "binance_futures": "ETRE external worker (strategy runs outside ALODBE)",
    "bealod_solana": "BEALOD SMA3/5 observation strategy (V131 parity, max 5 positions)",
}
EQUITY_STRATEGY = "SMA20/50 daily research replay (research only)"


def market_automation(
    engine: MarketEngine,
    *,
    quote_configured: bool,
    bealod: dict,
    champion: dict | None = None,
) -> dict:
    blockers: list[str] = []
    if engine.id == "binance_futures":
        blockers += ["execution_managed_by_external_etre", "etre_central_risk_not_linked"]
    elif engine.id == "bealod_solana":
        if not bealod.get("worker_running"):
            blockers.append("bealod_observation_scan_not_running")
        blockers += ["bealod_size_quote_provider_missing", "bealod_paper_cycle_not_scheduled"]
    elif engine.spec.asset_class is AssetClass.EQUITY:
        if not quote_configured:
            blockers.append("execution_quote_source_not_configured")
        blockers.append("equity_auto_paper_scheduler_not_implemented")
    state = "RUNNING" if not blockers else "BLOCKED"
    result: dict[str, Any] = {
        "auto_paper": state,
        "blockers": blockers,
        "strategy": STRATEGIES.get(engine.id, EQUITY_STRATEGY),
        # Research champion chosen by an operator; it never places or sizes orders.
        "promoted_ai_model": (
            {"model_id": champion["model_id"], "promoted_at": champion["promoted_at"]}
            if champion
            else None
        ),
        "model_promotion_requires_operator": True,
    }
    return result


__all__ = ["market_automation"]
