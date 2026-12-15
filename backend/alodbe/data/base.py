"""Common interface for market data source adapters.

Rules:
* Adapters return only data they actually obtained. They never synthesize prices.
* Only free data sources are allowed (no paid APIs).
* Credentials, if a free source needs any, come from environment variables only.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum


class Timeframe(StrEnum):
    M1 = "1m"
    M5 = "5m"
    M15 = "15m"
    H1 = "1h"
    H4 = "4h"
    D1 = "1d"


class AdapterState(StrEnum):
    NOT_CONFIGURED = "not_configured"
    READY = "ready"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class Candle:
    symbol: str
    timeframe: Timeframe
    open_time: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal

    def __post_init__(self) -> None:
        if self.open_time.utcoffset() is None:
            raise ValueError("Candle.open_time must be timezone-aware")
        prices = (self.open, self.high, self.low, self.close)
        if not all(p.is_finite() and p > 0 for p in prices):
            raise ValueError("Candle prices must be finite and positive")
        if not self.volume.is_finite():
            raise ValueError("Candle volume must be finite")
        if self.high < max(self.open, self.close, self.low):
            raise ValueError(f"Invalid candle for {self.symbol}: high below open/close/low")
        if self.low > min(self.open, self.close):
            raise ValueError(f"Invalid candle for {self.symbol}: low above open/close")
        if self.volume < 0:
            raise ValueError("Candle volume cannot be negative")


@dataclass(frozen=True, slots=True)
class AdapterHealth:
    state: AdapterState
    detail: str = ""


@dataclass(frozen=True, slots=True)
class AdapterInfo:
    id: str
    name: str
    markets: tuple[str, ...]
    is_free: bool
    requires_network: bool
    description: str = ""


class DataSourceAdapter(ABC):
    """Base class every market data adapter must implement."""

    info: AdapterInfo

    @abstractmethod
    def health(self) -> AdapterHealth: ...

    @abstractmethod
    def list_symbols(self) -> list[str]: ...

    @abstractmethod
    def fetch_candles(
        self,
        symbol: str,
        timeframe: Timeframe,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int | None = None,
    ) -> list[Candle]: ...


class DataSourceError(RuntimeError):
    pass
