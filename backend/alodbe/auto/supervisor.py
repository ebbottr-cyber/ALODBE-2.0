"""Builds and supervises the six independent auto-paper workers."""

from __future__ import annotations

import re
from typing import Any

from alodbe.auto.bealod import BealodAutomation
from alodbe.auto.delayed_equity import DelayedEquityAutomation
from alodbe.auto.signals import EquitySmaSignals
from alodbe.auto.worker import AutoPaperWorker, QuoteDrivenAutomation
from alodbe.core.clock import Clock
from alodbe.core.db import Database
from alodbe.data.base import DataSourceError
from alodbe.data.binance_quotes import BinanceFundingHistory, BinancePublicQuotes
from alodbe.data.candles import BinanceKlines, CandleStore
from alodbe.data.delayed_equity import DelayedEquityFeed
from alodbe.data.operator_feed import OperatorQuoteFeed, feed_path
from alodbe.data.registry import DataSourceRegistry
from alodbe.markets.bealod_paper import BealodPaperCycle, SizedPoolQuoteProvider
from alodbe.markets.bealod_shadow import BealodShadow, Watch
from alodbe.markets.binance_trend import BinanceTrendSignals
from alodbe.markets.etre_signals import EtreSignalFile
from alodbe.markets.registry import MarketRegistry
from alodbe.paper.ledger import PaperLedger
from alodbe.risk.manager import RiskManager

EQUITY_MARKETS = ("bist", "nasdaq", "nyse", "xetra")
UNIVERSE_MARKETS = (*EQUITY_MARKETS, "binance_futures")
BINANCE_SIGNAL_SOURCES = ("etre_file", "alodbe_trend_v1")
_SYMBOL = re.compile(r"[A-Z0-9][A-Z0-9.\-]{0,19}")
_BINANCE_SYMBOL = re.compile(r"[A-Z0-9]{2,20}USDT")
INTERVALS = {"binance_futures": 15.0, "bealod_solana": 15.0}
EQUITY_INTERVAL = 60.0


def parse_universe(raw: tuple[str, ...]) -> dict[str, tuple[str, ...]]:
    out: dict[str, tuple[str, ...]] = {}
    for item in raw:
        market, _, symbols = item.partition("=")
        market = market.strip()
        if market not in UNIVERSE_MARKETS:
            raise ValueError(f"auto_paper_universe_unknown_market:{market}")
        values = tuple(s.strip().upper() for s in symbols.split(",") if s.strip())
        pattern = _BINANCE_SYMBOL if market == "binance_futures" else _SYMBOL
        limit = 10 if market == "binance_futures" else 20
        if not values or len(values) > limit or not all(pattern.fullmatch(v) for v in values):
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


def _bealod_entry_blocked(_: Watch) -> None:
    raise DataSourceError("bealod_entry_risk_evidence_missing")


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
    delayed_equity_feeds: tuple[str, ...] = (),
    binance_quotes: BinancePublicQuotes | None,
    binance_funding: BinanceFundingHistory | None,
    etre_signal_file,
    bealod_shadow: BealodShadow,
    binance_signal_source: str = "etre_file",
    binance_klines: BinanceKlines | None = None,
    bealod_provider: SizedPoolQuoteProvider | None,
    bealod_entry_check=_bealod_entry_blocked,
    champion=None,
    instance_id: str | None = None,
) -> AutoPaperSupervisor:
    symbols = parse_universe(universe)
    unknown = set(quote_feed_markets) - set(EQUITY_MARKETS)
    if unknown:
        raise ValueError(f"quote_feed_unknown_market:{sorted(unknown)}")
    delayed = {}
    for binding in delayed_equity_feeds:
        market, _, value = binding.partition("=")
        source, _, permission = value.partition(",")
        if (
            market not in EQUITY_MARKETS
            or market in delayed
            or market in quote_feed_markets
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,99}", source)
            or not permission.strip()
            or permission != permission.strip()
            or len(permission) > 200
        ):
            raise ValueError("invalid_or_conflicting_delayed_equity_feed_binding")
        delayed[market] = DelayedEquityFeed(
            data_dir / "feeds" / market / "delayed_equity.json",
            market,
            source,
            permission,
        )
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
    if binance_signal_source not in BINANCE_SIGNAL_SOURCES:
        raise ValueError(f"binance_signal_source_unknown:{binance_signal_source}")
    if binance_signal_source == "alodbe_trend_v1":
        signals = BinanceTrendSignals(
            CandleStore(db), binance_klines, clock, symbols.get("binance_futures", ())
        )
    else:
        signals = EtreSignalFile(etre_signal_file, clock)
    make(
        binance,
        QuoteDrivenAutomation(binance, signals, binance_quotes, funding=binance_funding),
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
                entry_check=bealod_entry_check,
            ),
        ),
        INTERVALS["bealod_solana"],
    )
    for market_id in EQUITY_MARKETS:
        engine = markets.get(market_id)
        signals = EquitySmaSignals(engine, data_sources, symbols.get(market_id, ()))
        if market_id in delayed:
            make(
                engine,
                DelayedEquityAutomation(engine, signals, delayed[market_id]),
                EQUITY_INTERVAL,
            )
            continue
        feed = None
        if market_id in quote_feed_markets:
            feed = OperatorQuoteFeed(market_id, feed_path(data_dir, market_id), clock)
        make(
            engine,
            QuoteDrivenAutomation(
                engine,
                signals,
                feed,
                provider_blocker=feed.check if feed is not None else None,
                max_entry_notional=None,
            ),
            EQUITY_INTERVAL,
        )
    return AutoPaperSupervisor(workers)


__all__ = ["AutoPaperSupervisor", "build_supervisor", "parse_universe"]
