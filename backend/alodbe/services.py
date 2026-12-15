"""Service container: wires the modules together once per app instance."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from alodbe.ai.promotion import PromotionService
from alodbe.ai.registry import IntegrationRegistry, ModelRegistry, TrainingService
from alodbe.config import Settings
from alodbe.core.clock import Clock, SystemClock
from alodbe.core.db import Database
from alodbe.core.isolated import WorkerLimits
from alodbe.core.resources import ResearchGate
from alodbe.data.binance_quotes import BinancePublicQuotes
from alodbe.data.csv_adapter import CsvFileAdapter
from alodbe.data.equity_updates import EQUITY_MARKETS, EquityUpdatesAdapter
from alodbe.data.quotes import QuoteRegistry
from alodbe.data.registry import DataSourceRegistry
from alodbe.data.solana_observations import SolanaPoolObservations
from alodbe.data.v131_archive import ARCHIVE_FILENAME, V131ArchiveAdapter
from alodbe.markets.bealod_shadow import BealodShadow, parse_watches
from alodbe.markets.registry import MARKET_IDS, MarketRegistry
from alodbe.office.bridge import (
    DecisionSupportBridge,
    LocalOfficeHealthBridge,
    UnconnectedOfficeBridge,
)
from alodbe.paper.ledger import PaperLedger
from alodbe.risk.manager import RiskManager


@dataclass
class Services:
    settings: Settings
    clock: Clock
    db: Database
    data_sources: DataSourceRegistry
    quotes: QuoteRegistry
    binance_observations: BinancePublicQuotes | None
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
    started_monotonic: float = field(default_factory=time.monotonic)

    def close(self) -> None:
        self.bealod_shadow.stop()
        self.training.shutdown()


def build_services(
    settings: Settings,
    clock: Clock | None = None,
    integrations: IntegrationRegistry | None = None,
) -> Services:
    clock = clock or SystemClock()
    gate = ResearchGate(settings.research_min_available_mib, settings.research_max_used_pct)
    watches = parse_watches(settings.bealod_watchlist)
    solana = SolanaPoolObservations(clock) if settings.solana_observations_approved else None
    if settings.bealod_auto_scan and (solana is None or not watches):
        raise ValueError("bealod_auto_scan_requires_approved_source_and_watchlist")
    office: DecisionSupportBridge = UnconnectedOfficeBridge()
    port, ca = settings.office_health_port, settings.office_ca_file
    if (port is None) != (ca is None):
        raise ValueError("office_health_requires_port_and_ca_file")
    if port is not None and ca is not None:
        if port == settings.port:
            raise ValueError("office_health_port_must_differ_from_backend")
        office = LocalOfficeHealthBridge(port, ca, clock)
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
    for market_id in MARKET_IDS:
        data_sources.register(V131ArchiveAdapter(archive, market_id))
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
    # A previous process cannot still be training: release its stale queue lock.
    training.recover_interrupted()
    return Services(
        settings=settings,
        clock=clock,
        db=db,
        data_sources=data_sources,
        quotes=QuoteRegistry(clock),
        binance_observations=(
            BinancePublicQuotes() if settings.binance_observations_approved else None
        ),
        solana_observations=solana,
        bealod_shadow=BealodShadow(db, clock, solana, watches, settings.bealod_auto_scan),
        markets=markets,
        risk=risk,
        ledger=ledger,
        integrations=integrations,
        models=models,
        training=training,
        promotions=PromotionService(db, models, training, clock),
        research_gate=gate,
        office=office,
    )
