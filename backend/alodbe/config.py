"""Application settings loaded from environment variables (prefix ``ALODBE_``).

No secrets live in code. API keys, if ever needed, are read from the environment
or a local ``.env`` file that is git-ignored.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

DEFAULT_PORT = 8710
BACKEND_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_ROOT.parent


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    host: str = "127.0.0.1"
    port: int = DEFAULT_PORT
    log_level: str = "INFO"
    access_token: str | None = field(default=None, repr=False)
    binance_observations_approved: bool = False
    solana_observations_approved: bool = False
    bealod_auto_scan: bool = False
    bealod_watchlist: tuple[str, ...] = ()
    etre_status_file: Path | None = None
    #: ETRE -> ALODBE signal contract file (alodbe.etre_signal.v1); None = not published.
    etre_signal_file: Path | None = None
    #: Binance signal source: "etre_file" (ETRE signal contract) or "alodbe_trend_v1"
    #: (independent ALODBE strategy, never presented as ETRE). Chosen by the operator.
    binance_signal_source: str = "etre_file"
    #: Operator approved the dynamic BEALOD watchlist built by the token scanner.
    bealod_dynamic_watchlist: bool = False
    #: Operator approved the public bookTicker *stream* (separate from REST approval).
    binance_stream_approved: bool = False
    #: Operator approved GeckoTerminal pool discovery (separate from DEX Screener).
    bealod_gecko_approved: bool = False
    bealod_dex_approved: bool = False
    #: Operator-approved licensed quote feeds per equity market (see data/operator_feed).
    quote_feed_markets: tuple[str, ...] = ()
    delayed_equity_feeds: tuple[str, ...] = ()
    #: Auto-paper symbol universe, e.g. ("nasdaq=AAPL,MSFT", "bist=THYAO").
    auto_paper_universe: tuple[str, ...] = ()
    #: Operator approved the Jupiter quote + Solana RPC sources for BEALOD sizes.
    bealod_size_quotes_approved: bool = False
    #: Start workers the operator activated earlier when the app starts.
    auto_paper_autostart: bool = True
    equity_sync_plan: Path | None = None
    office_health_port: int | None = None
    office_ca_file: Path | None = None
    office_read_token: str | None = field(default=None, repr=False)
    research_min_available_mib: int = 2048
    research_max_used_pct: int = 85
    training_timeout_seconds: int = 3600
    training_max_rss_mib: int = 4096
    data_dir: Path = field(default_factory=lambda: REPO_ROOT / "var")
    db_filename: str = "alodbe.db"
    frontend_dist: Path = field(default_factory=lambda: REPO_ROOT / "frontend" / "dist")
    cors_origins: tuple[str, ...] = ("http://localhost:5173", "http://127.0.0.1:5173")
    # Hard rule of FOUNDATION: live order routing does not exist. This flag is read
    # only to *refuse* startup if someone tries to enable it.
    live_trading_requested: bool = False

    @property
    def db_path(self) -> Path:
        return self.data_dir / self.db_filename

    @classmethod
    def from_env(cls) -> Settings:
        data_dir = os.environ.get("ALODBE_DATA_DIR")
        dist = os.environ.get("ALODBE_FRONTEND_DIST")
        cors = os.environ.get("ALODBE_CORS_ORIGINS")
        etre_status_file = os.environ.get("ALODBE_ETRE_STATUS_FILE")
        etre_signal_file = os.environ.get("ALODBE_ETRE_SIGNAL_FILE")
        feeds = os.environ.get("ALODBE_QUOTE_FEED_MARKETS", "")
        delayed_feeds = os.environ.get("ALODBE_DELAYED_EQUITY_FEEDS", "")
        universe = os.environ.get("ALODBE_AUTO_PAPER_UNIVERSE", "")
        bealod_watchlist = os.environ.get("ALODBE_BEALOD_WATCHLIST", "")
        equity_sync_plan = os.environ.get("ALODBE_EQUITY_SYNC_PLAN")
        office_port = os.environ.get("ALODBE_OFFICE_HEALTH_PORT")
        office_ca = os.environ.get("ALODBE_OFFICE_CA_FILE")
        base = cls()
        return cls(
            host=os.environ.get("ALODBE_HOST", base.host),
            port=int(os.environ.get("ALODBE_PORT", base.port)),
            log_level=os.environ.get("ALODBE_LOG_LEVEL", base.log_level),
            access_token=os.environ.get("ALODBE_ACCESS_TOKEN"),
            binance_observations_approved=_env_bool("ALODBE_BINANCE_OBSERVATIONS_APPROVED", False),
            solana_observations_approved=_env_bool("ALODBE_SOLANA_OBSERVATIONS_APPROVED", False),
            bealod_auto_scan=_env_bool("ALODBE_BEALOD_AUTO_SCAN", False),
            bealod_watchlist=tuple(v.strip() for v in bealod_watchlist.split(",") if v.strip()),
            etre_status_file=Path(etre_status_file) if etre_status_file else None,
            etre_signal_file=Path(etre_signal_file) if etre_signal_file else None,
            quote_feed_markets=tuple(v.strip() for v in feeds.split(",") if v.strip()),
            delayed_equity_feeds=tuple(v.strip() for v in delayed_feeds.split(";") if v.strip()),
            binance_signal_source=os.environ.get("ALODBE_BINANCE_SIGNAL_SOURCE", "etre_file"),
            bealod_dynamic_watchlist=_env_bool("ALODBE_BEALOD_DYNAMIC_WATCHLIST", False),
            binance_stream_approved=_env_bool("ALODBE_BINANCE_STREAM_APPROVED", False),
            bealod_gecko_approved=_env_bool("ALODBE_BEALOD_GECKO_APPROVED", False),
            bealod_dex_approved=_env_bool("ALODBE_BEALOD_DEX_APPROVED", False),
            auto_paper_universe=tuple(v.strip() for v in universe.split(";") if v.strip()),
            bealod_size_quotes_approved=_env_bool("ALODBE_BEALOD_SIZE_QUOTES_APPROVED", False),
            auto_paper_autostart=_env_bool("ALODBE_AUTO_PAPER_AUTOSTART", True),
            equity_sync_plan=Path(equity_sync_plan) if equity_sync_plan else None,
            office_health_port=int(office_port) if office_port else None,
            office_ca_file=Path(office_ca) if office_ca else None,
            office_read_token=os.environ.get("ALODBE_OFFICE_READ_TOKEN"),
            research_min_available_mib=int(os.environ.get("ALODBE_RESEARCH_MIN_RAM_MIB", "2048")),
            research_max_used_pct=int(os.environ.get("ALODBE_RESEARCH_MAX_RAM_PCT", "85")),
            training_timeout_seconds=int(os.environ.get("ALODBE_TRAINING_TIMEOUT_S", "3600")),
            training_max_rss_mib=int(os.environ.get("ALODBE_TRAINING_MAX_RSS_MIB", "4096")),
            data_dir=Path(data_dir) if data_dir else base.data_dir,
            db_filename=os.environ.get("ALODBE_DB_FILENAME", base.db_filename),
            frontend_dist=Path(dist) if dist else base.frontend_dist,
            cors_origins=tuple(o.strip() for o in cors.split(",") if o.strip())
            if cors
            else base.cors_origins,
            live_trading_requested=_env_bool("ALODBE_LIVE_TRADING", False),
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings.from_env()
