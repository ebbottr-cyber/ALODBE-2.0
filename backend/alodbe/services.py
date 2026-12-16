"""Service container: wires the modules together once per app instance."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

from alodbe.ai.optimization_service import OptimizationService
from alodbe.ai.promotion import PromotionService
from alodbe.ai.registry import IntegrationRegistry, ModelRegistry, TrainingService
from alodbe.auto.replay_service import EquityReplayService
from alodbe.auto.supervisor import (
    AutoPaperSupervisor,
    _bealod_entry_blocked,
    build_supervisor,
    parse_universe,
)
from alodbe.config import Settings
from alodbe.core.clock import Clock, SystemClock
from alodbe.core.db import Database
from alodbe.core.isolated import WorkerLimits
from alodbe.core.procident import InstanceLock
from alodbe.core.resources import ResearchGate
from alodbe.data.binance_hybrid_quotes import BinanceHybridQuotes
from alodbe.data.binance_quotes import BinanceFundingHistory, BinancePublicQuotes
from alodbe.data.binance_stream import BinanceBookStream
from alodbe.data.binance_stream_transport import BinanceStreamTransport
from alodbe.data.candles import BinanceKlines
from alodbe.data.csv_adapter import CsvFileAdapter
from alodbe.data.equity_sync import EquitySync, load_sync_plan
from alodbe.data.equity_updates import EQUITY_MARKETS, EquityUpdatesAdapter
from alodbe.data.history_catalog import CATALOG_FILENAME, V131Catalog
from alodbe.data.jupiter_quotes import JupiterSizedQuotes
from alodbe.data.quotes import QuoteRegistry
from alodbe.data.registry import DataSourceRegistry
from alodbe.data.solana_observations import SolanaPoolObservations
from alodbe.data.v131_archive import ARCHIVE_FILENAME, V131ArchiveAdapter
from alodbe.markets.bealod_scanner import (
    REAL_TRADE_LIMITS,
    BealodScanner,
    BealodWatchlistService,
    held_watches,
    merge_watchlist,
)
from alodbe.markets.bealod_shadow import BealodShadow, parse_watches
from alodbe.markets.registry import MARKET_IDS, MarketRegistry
from alodbe.office.bridge import (
    DecisionSupportBridge,
    LocalOfficeHealthBridge,
    UnconnectedOfficeBridge,
)
from alodbe.paper.ledger import PaperLedger
from alodbe.risk.manager import RiskManager

log = logging.getLogger(__name__)


@dataclass
class Services:
    settings: Settings
    clock: Clock
    db: Database
    data_sources: DataSourceRegistry
    quotes: QuoteRegistry
    binance_observations: BinancePublicQuotes | BinanceHybridQuotes | None
    solana_observations: SolanaPoolObservations | None
    bealod_shadow: BealodShadow
    markets: MarketRegistry
    risk: RiskManager
    ledger: PaperLedger
    integrations: IntegrationRegistry
    models: ModelRegistry
    training: TrainingService
    promotions: PromotionService
    research_gate: ResearchGate
    office: DecisionSupportBridge
    auto: AutoPaperSupervisor
    equity_sync: EquitySync | None = None
    equity_sync_blocker: str = "equity_sync_permission_unverified"
    history_catalog: V131Catalog | None = None
    bealod_watchlist: BealodWatchlistService | None = None
    instance_lock: InstanceLock | None = None
    optimizations: OptimizationService | None = None
    replays: EquityReplayService | None = None
    binance_transport: BinanceStreamTransport | None = None
    started_monotonic: float = field(default_factory=time.monotonic)

    def close(self) -> None:
        try:
            if self.equity_sync is not None and not self.equity_sync.stop():
                log.warning("equity history worker did not stop within 6s")
            self.auto.stop_all()
            if self.bealod_watchlist is not None:
                self.bealod_watchlist.stop()
            self.bealod_shadow.stop()
            self.training.shutdown()
            if self.optimizations is not None:
                self.optimizations.join(5.0)
        finally:
            if self.binance_transport is not None:
                self.binance_transport.stop()
                if not self.binance_transport.join(6.0):
                    log.warning("binance stream thread did not stop within 6s")
            if self.instance_lock is not None:
                self.instance_lock.release()


def build_services(
    settings: Settings,
    clock: Clock | None = None,
    integrations: IntegrationRegistry | None = None,
) -> Services:
    clock = clock or SystemClock()
    gate = ResearchGate(settings.research_min_available_mib, settings.research_max_used_pct)
    watches = parse_watches(settings.bealod_watchlist)
    solana = SolanaPoolObservations(clock) if settings.solana_observations_approved else None
    if settings.bealod_auto_scan and (
        solana is None or not (watches or settings.bealod_dynamic_watchlist)
    ):
        raise ValueError("bealod_auto_scan_requires_approved_source_and_watchlist")
    if settings.bealod_dynamic_watchlist and solana is None:
        raise ValueError("bealod_dynamic_watchlist_requires_solana_approval")
    office: DecisionSupportBridge = UnconnectedOfficeBridge()
    port, ca = settings.office_health_port, settings.office_ca_file
    if (port is None) != (ca is None):
        raise ValueError("office_health_requires_port_and_ca_file")
    if port is not None and ca is not None:
        if port == settings.port:
            raise ValueError("office_health_port_must_differ_from_backend")
        office = LocalOfficeHealthBridge(port, ca, clock)
    # One ALODBE process per database: a second instance would race the workers,
    # the training queue and the day-start bookkeeping.
    instance_lock = InstanceLock(settings.db_path.with_name(settings.db_filename + ".lock"))
    instance_lock.acquire()
    try:
        return _build(settings, clock, integrations, gate, watches, solana, office, instance_lock)
    except BaseException:
        instance_lock.release()
        raise


def _held_bealod_mints(db: Database) -> set[str]:
    with db.connection() as conn:
        return {
            r[0]
            for r in conn.execute(
                "SELECT p.symbol FROM paper_positions p JOIN paper_accounts a "
                "ON a.id=p.account_id WHERE a.market_id='bealod_solana' AND "
                "CAST(p.quantity AS REAL)!=0"
            )
        }


def _binance_stream(clock: Clock, symbols) -> BinanceStreamTransport | None:
    try:
        from websocket import WebSocketTimeoutException, create_connection
    except ImportError:  # dependency missing: REST-only, never a silent fake stream
        log.warning("websocket-client not installed; Binance stream disabled")
        return None
    return BinanceStreamTransport(
        BinanceBookStream(clock),
        symbols,
        create_connection,
        timeout_errors=(WebSocketTimeoutException, TimeoutError),
    )


def _build(settings, clock, integrations, gate, watches, solana, office, instance_lock):
    db = Database(settings.db_path)
    db.initialize()
    data_sources = DataSourceRegistry()
    # Local CSV directory: free, offline, user-supplied data. Empty until files are added.
    # Unscoped CSV is research-only; a file must be placed under its market
    # directory before it can establish market-specific data availability.
    data_sources.register(CsvFileAdapter(settings.data_dir / "csv", markets=()))
    for market_id in MARKET_IDS:
        data_sources.register(
            CsvFileAdapter(
                settings.data_dir / "csv" / market_id,
                markets=(market_id,),
                adapter_id=f"csv_{market_id}",
            )
        )
    archive = settings.data_dir / "history" / ARCHIVE_FILENAME
    # Derived, ALODBE-owned index of the read-only snapshot; built in the background.
    history_catalog = V131Catalog(archive, settings.data_dir / "cache" / CATALOG_FILENAME)
    history_catalog.ensure(background=True)
    archives = {}
    for market_id in MARKET_IDS:
        adapter = V131ArchiveAdapter(archive, market_id, history_catalog)
        archives[market_id] = adapter
        data_sources.register(adapter)
    equity_sync = None
    equity_sync_blocker = "equity_sync_permission_unverified"
    if settings.equity_sync_plan is not None:
        try:
            feed, jobs = load_sync_plan(settings.equity_sync_plan)
            equity_sync = EquitySync(db, clock, feed, jobs, archives, catalog=history_catalog)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
            equity_sync_blocker = "equity_sync_plan_invalid_or_unapproved"
    for market_id in EQUITY_MARKETS:
        data_sources.register(EquityUpdatesAdapter(db, market_id))
    markets = MarketRegistry(data_sources)
    risk = RiskManager(db, clock)
    ledger = PaperLedger(db, risk, clock)
    integrations = integrations or IntegrationRegistry()
    models = ModelRegistry(db, integrations, clock)
    training = TrainingService(
        db,
        models,
        integrations,
        data_sources,
        clock,
        research_gate=gate,
        limits=WorkerLimits(settings.training_timeout_seconds, settings.training_max_rss_mib),
    )
    # Fail only jobs whose owner process is gone (lease/PID check), never a live one.
    training.recover_interrupted()
    promotions = PromotionService(db, models, training, clock)
    optimizations = OptimizationService(db, data_sources, gate, clock)
    replays = EquityReplayService(db, data_sources, markets, risk, gate, clock)
    binance_quotes = (
        BinancePublicQuotes(clock=clock) if settings.binance_observations_approved else None
    )
    held = held_watches(db)
    watchlist = merge_watchlist(watches, held, _held_bealod_mints(db), ())
    bealod_shadow = BealodShadow(
        db, clock, solana, watchlist, settings.bealod_auto_scan, settings.bealod_dynamic_watchlist
    )
    bealod_quotes = JupiterSizedQuotes() if settings.bealod_size_quotes_approved else None
    bealod_watchlist = None
    bealod_scanner = None
    if settings.bealod_dynamic_watchlist:
        bealod_scanner = BealodScanner(
            db,
            clock,
            bealod_quotes,
            limits=REAL_TRADE_LIMITS,
            gecko_approved=settings.bealod_gecko_approved,
            dex_approved=settings.bealod_dex_approved,
        )
        bealod_watchlist = BealodWatchlistService(
            bealod_scanner,
            bealod_shadow,
            watches,
            lambda: _held_bealod_mints(db),
        )
    transport = None
    symbols = parse_universe(settings.auto_paper_universe).get("binance_futures", ())
    # The stream is a separate source: it needs its own approval on top of REST's.
    if binance_quotes is not None and settings.binance_stream_approved and symbols:
        transport = _binance_stream(clock, symbols)
        if transport is not None:
            binance_quotes = BinanceHybridQuotes(transport.book, binance_quotes)
    auto = build_supervisor(
        db=db,
        ledger=ledger,
        risk=risk,
        clock=clock,
        markets=markets,
        data_sources=data_sources,
        data_dir=settings.data_dir,
        universe=settings.auto_paper_universe,
        quote_feed_markets=settings.quote_feed_markets,
        delayed_equity_feeds=settings.delayed_equity_feeds,
        binance_quotes=binance_quotes,
        binance_funding=BinanceFundingHistory() if binance_quotes is not None else None,
        etre_signal_file=settings.etre_signal_file,
        bealod_shadow=bealod_shadow,
        binance_signal_source=settings.binance_signal_source,
        # Public klines use the same operator approval as the public book ticker.
        binance_klines=BinanceKlines() if binance_quotes is not None else None,
        bealod_provider=bealod_quotes,
        bealod_entry_check=bealod_scanner.check_entry if bealod_scanner else _bealod_entry_blocked,
        champion=promotions.champion,
        instance_id=training.instance_id,
    )
    services = Services(
        settings=settings,
        clock=clock,
        db=db,
        data_sources=data_sources,
        quotes=QuoteRegistry(clock),
        binance_observations=binance_quotes,
        solana_observations=solana,
        bealod_shadow=bealod_shadow,
        markets=markets,
        risk=risk,
        ledger=ledger,
        integrations=integrations,
        models=models,
        training=training,
        promotions=promotions,
        optimizations=optimizations,
        replays=replays,
        research_gate=gate,
        office=office,
        auto=auto,
        equity_sync=equity_sync,
        equity_sync_blocker=equity_sync_blocker,
        history_catalog=history_catalog,
        bealod_watchlist=bealod_watchlist,
        instance_lock=instance_lock,
        binance_transport=transport,
    )
    if transport is not None:
        transport.start()
    return services
