"""Builds and supervises the six independent auto-paper workers."""

from __future__ import annotations

import re
from typing import Any

from alodbe.auto.bealod import BealodAutomation
from alodbe.auto.signals import EquitySmaSignals
from alodbe.auto.worker import AutoPaperWorker, QuoteDrivenAutomation
from alodbe.core.clock import Clock
from alodbe.core.db import Database
from alodbe.data.binance_quotes import BinanceFundingHistory, BinancePublicQuotes
from alodbe.data.operator_feed import OperatorQuoteFeed, feed_path
from alodbe.data.registry import DataSourceRegistry
from alodbe.markets.bealod_paper import BealodPaperCycle, SizedPoolQuoteProvider
from alodbe.markets.bealod_shadow import BealodShadow
from alodbe.markets.etre_signals import EtreSignalFile
from alodbe.markets.registry import MarketRegistry
from alodbe.paper.ledger import PaperLedger
from alodbe.risk.manager import RiskManager

EQUITY_MARKETS = ("bist", "nasdaq", "nyse", "xetra")
_SYMBOL = re.compile(r"[A-Z0-9][A-Z0-9.\-]{0,19}")
INTERVALS = {"binance_futures": 15.0, "bealod_solana": 15.0}
EQUITY_INTERVAL = 60.0


def parse_universe(raw: tuple[str, ...]) -> dict[str, tuple[str, ...]]:
    out: dict[str, tuple[str, ...]] = {}
    for item in raw:
        market, _, symbols = item.partition("=")
        market = market.strip()
        if market not in EQUITY_MARKETS:
            raise ValueError(f"auto_paper_universe_unknown_market:{market}")
        values = tuple(s.strip().upper() for s in symbols.split(",") if s.strip())
        if not values or len(values) > 20 or not all(_SYMBOL.fullmatch(v) for v in values):
            raise ValueError(f"auto_paper_universe_invalid_symbols:{market}")
        out[market] = values
    return out


class AutoPaperSupervisor:
    def __init__(self, workers: dict[str, AutoPaperWorker]) -> None:
        self.workers = workers

    def get(self, market_id: str) -> AutoPaperWorker:
        return self.workers[market_id]

    def start_enabled(self) -> list[str]:
        return [m for m, w in self.workers.items() if w.start()]

    def stop_all(self) -> None:
        for w in self.workers.values():
            w.stop()

    def status(self) -> dict[str, Any]:
        return {m: w.status() for m, w in self.workers.items()}


def build_supervisor(
    *,
    db: Database,
    ledger: PaperLedger,
    risk: RiskManager,
    clock: Clock,
    markets: MarketRegistry,
    data_sources: DataSourceRegistry,
    data_dir,
    universe: tuple[str, ...],
    quote_feed_markets: tuple[str, ...],
    binance_quotes: BinancePublicQuotes | None,
    binance_funding: BinanceFundingHistory | None,
    etre_signal_file,
    bealod_shadow: BealodShadow,
    bealod_provider: SizedPoolQuoteProvider | None,
    champion=None,
    instance_id: str | None = None,
) -> AutoPaperSupervisor:
    symbols = parse_universe(universe)
    unknown = set(quote_feed_markets) - set(EQUITY_MARKETS)
    if unknown:
        raise ValueError(f"quote_feed_unknown_market:{sorted(unknown)}")
    workers: dict[str, AutoPaperWorker] = {}

    def make(engine, automation, interval):
        workers[engine.id] = AutoPaperWorker(
            db=db,
            ledger=ledger,
            risk=risk,
            clock=clock,
            engine=engine,
            automation=automation,
            interval_seconds=interval,
            instance_id=instance_id,
            champion=champion,
        )

    binance = markets.get("binance_futures")
    make(
        binance,
        QuoteDrivenAutomation(
            binance,
            EtreSignalFile(etre_signal_file, clock),
            binance_quotes,
            funding=binance_funding,
        ),
        INTERVALS["binance_futures"],
    )
    bealod_engine = markets.get("bealod_solana")
    make(
        bealod_engine,
        BealodAutomation(
            bealod_shadow,
            bealod_provider,
            lambda account_id, provider: BealodPaperCycle(
                ledger,
                bealod_engine,
                clock,
                bealod_shadow,
                account_id,
                provider,
                trades_db=db,
            ),
        ),
        INTERVALS["bealod_solana"],
    )
    for market_id in EQUITY_MARKETS:
        engine = markets.get(market_id)
        feed = None
        if market_id in quote_feed_markets:
            feed = OperatorQuoteFeed(market_id, feed_path(data_dir, market_id), clock)
        make(
            engine,
            QuoteDrivenAutomation(
                engine,
                EquitySmaSignals(engine, data_sources, symbols.get(market_id, ())),
                feed,
                provider_blocker=feed.check if feed is not None else None,
                max_entry_notional=None,
            ),
            EQUITY_INTERVAL,
        )
    return AutoPaperSupervisor(workers)


__all__ = ["AutoPaperSupervisor", "build_supervisor", "parse_universe"]
