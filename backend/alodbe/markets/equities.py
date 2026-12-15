"""Equity market engines: BIST, NASDAQ, NYSE, XETRA. Independent classes, own specs.

Sessions are weekday regular hours plus the static 2026-2027 holiday / early-close
calendar in :mod:`alodbe.markets.calendars` (fail-closed outside coverage; not verified
at runtime against official exchange notices).
"""

from datetime import time
from decimal import Decimal

from alodbe.markets.base import AssetClass, MarketEngine, MarketSpec, TradingSession

_HOLIDAY_NOTE = (
    "Static 2026-2027 holiday/early-close calendar (fail-closed outside coverage); "
    "not verified against official notices at runtime."
)


class BistEngine(MarketEngine):
    spec = MarketSpec(
        id="bist",
        name="Borsa Istanbul (BIST)",
        asset_class=AssetClass.EQUITY,
        quote_currency="TRY",
        timezone="Europe/Istanbul",
        session=TradingSession(open=time(10, 0), close=time(18, 0)),
        supports_short=False,
        max_leverage=Decimal("1"),
        min_quantity=Decimal("1"),
        quantity_step=Decimal("1"),
        allow_fractional=False,
        notes=("Paper only.", _HOLIDAY_NOTE),
    )

    def normalize_symbol(self, symbol: str) -> str:
        sym = super().normalize_symbol(symbol)
        return sym.removesuffix(".IS")


class NasdaqEngine(MarketEngine):
    spec = MarketSpec(
        id="nasdaq",
        name="NASDAQ",
        asset_class=AssetClass.EQUITY,
        quote_currency="USD",
        timezone="America/New_York",
        session=TradingSession(open=time(9, 30), close=time(16, 0)),
        supports_short=True,
        max_leverage=Decimal("1"),
        min_quantity=Decimal("1"),
        quantity_step=Decimal("1"),
        allow_fractional=False,
        notes=("Paper only.", _HOLIDAY_NOTE),
    )


class NyseEngine(MarketEngine):
    spec = MarketSpec(
        id="nyse",
        name="New York Stock Exchange (NYSE)",
        asset_class=AssetClass.EQUITY,
        quote_currency="USD",
        timezone="America/New_York",
        session=TradingSession(open=time(9, 30), close=time(16, 0)),
        supports_short=True,
        max_leverage=Decimal("1"),
        min_quantity=Decimal("1"),
        quantity_step=Decimal("1"),
        allow_fractional=False,
        notes=("Paper only.", _HOLIDAY_NOTE),
    )


class XetraEngine(MarketEngine):
    spec = MarketSpec(
        id="xetra",
        name="XETRA (Deutsche Börse)",
        asset_class=AssetClass.EQUITY,
        quote_currency="EUR",
        timezone="Europe/Berlin",
        session=TradingSession(open=time(9, 0), close=time(17, 30)),
        supports_short=False,
        max_leverage=Decimal("1"),
        min_quantity=Decimal("1"),
        quantity_step=Decimal("1"),
        allow_fractional=False,
        notes=("Paper only.", _HOLIDAY_NOTE),
    )

    def normalize_symbol(self, symbol: str) -> str:
        return super().normalize_symbol(symbol).removesuffix(".DE")
