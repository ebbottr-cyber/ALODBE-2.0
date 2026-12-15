"""Builds the six independent market engines."""

from __future__ import annotations

from alodbe.data.registry import DataSourceRegistry
from alodbe.markets.base import MarketEngine
from alodbe.markets.bealod_solana import BealodSolanaEngine
from alodbe.markets.binance_futures import BinanceFuturesEngine
from alodbe.markets.equities import BistEngine, NasdaqEngine, NyseEngine, XetraEngine

ENGINE_CLASSES: tuple[type[MarketEngine], ...] = (
    BinanceFuturesEngine,
    BealodSolanaEngine,
    BistEngine,
    NasdaqEngine,
    NyseEngine,
    XetraEngine,
)

MARKET_IDS: tuple[str, ...] = tuple(cls.spec.id for cls in ENGINE_CLASSES)


class MarketRegistry:
    def __init__(self, data_sources: DataSourceRegistry | None = None) -> None:
        self._engines: dict[str, MarketEngine] = {
            cls.spec.id: cls(data_sources) for cls in ENGINE_CLASSES
        }

    def get(self, market_id: str) -> MarketEngine:
        try:
            return self._engines[market_id]
        except KeyError:
            raise KeyError(f"unknown market: {market_id}") from None

    def all(self) -> list[MarketEngine]:
        return list(self._engines.values())

    def __contains__(self, market_id: object) -> bool:
        return market_id in self._engines
