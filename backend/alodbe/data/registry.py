"""Registry of data source adapters, keyed by adapter id."""

from __future__ import annotations

from alodbe.data.base import DataSourceAdapter


class DataSourceRegistry:
    def __init__(self) -> None:
        self._adapters: dict[str, DataSourceAdapter] = {}

    def register(self, adapter: DataSourceAdapter) -> None:
        if adapter.info.id in self._adapters:
            raise ValueError(f"data adapter already registered: {adapter.info.id}")
        self._adapters[adapter.info.id] = adapter

    def get(self, adapter_id: str) -> DataSourceAdapter:
        return self._adapters[adapter_id]

    def for_market(self, market_id: str) -> list[DataSourceAdapter]:
        return [a for a in self._adapters.values() if market_id in a.info.markets]

    def all(self) -> list[DataSourceAdapter]:
        return list(self._adapters.values())
