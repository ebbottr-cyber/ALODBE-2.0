"""Market engine contract.

Each of the six markets has its own independent engine. Engines share this contract but
no mutable state: one engine failing or being disabled never affects another.

An engine:
* describes its market (:class:`MarketSpec`, trading sessions, instrument rules),
* validates orders against market rules,
* routes orders to the **paper** ledger only, after the central risk check.
  There is no live route; requesting one raises ``LiveTradingForbiddenError``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, time
from decimal import Decimal
from enum import StrEnum
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from alodbe.core.safety import TradingMode, assert_paper_mode
from alodbe.data.base import AdapterState

if TYPE_CHECKING:
    from alodbe.data.registry import DataSourceRegistry


class AssetClass(StrEnum):
    CRYPTO_PERPETUAL = "crypto_perpetual"
    CRYPTO_SPOT_DEX = "crypto_spot_dex"
    EQUITY = "equity"


class EngineState(StrEnum):
    #: Contract implemented, paper ledger usable, no data adapter attached yet.
    NO_DATA_SOURCE = "no_data_source"
    READY = "ready"
    DISABLED = "disabled"


@dataclass(frozen=True, slots=True)
class TradingSession:
    """Regular continuous session in the exchange's local time. ``None`` = 24/7."""

    open: time
    close: time
    weekdays: tuple[int, ...] = (0, 1, 2, 3, 4)  # Monday=0


@dataclass(frozen=True, slots=True)
class MarketSpec:
    id: str
    name: str
    asset_class: AssetClass
    quote_currency: str
    timezone: str
    session: TradingSession | None
    supports_short: bool
    max_leverage: Decimal
    min_quantity: Decimal
    quantity_step: Decimal
    allow_fractional: bool
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def is_24_7(self) -> bool:
        return self.session is None


@dataclass(frozen=True, slots=True)
class OrderRequest:
    symbol: str
    side: str  # "buy" | "sell"
    quantity: Decimal
    price: Decimal
    price_source: str
    order_type: str = "market"
    mode: TradingMode = TradingMode.PAPER


class OrderValidationError(ValueError):
    pass


class MarketEngine:
    """Default engine behaviour; each market subclasses it with its own spec/rules."""

    spec: MarketSpec

    def __init__(self, data_sources: DataSourceRegistry | None = None) -> None:
        self._data_sources = data_sources
        self.enabled = True

    # --- description -----------------------------------------------------
    @property
    def id(self) -> str:
        return self.spec.id

    def state(self) -> EngineState:
        if not self.enabled:
            return EngineState.DISABLED
        if self._data_sources is None:
            return EngineState.NO_DATA_SOURCE
        adapters = self._data_sources.for_market(self.id)
        # Only an adapter that reports itself READY counts; a registered but unconfigured
        # adapter (e.g. an empty CSV directory) does not make the engine ready.
        if not any(a.health().state is AdapterState.READY for a in adapters):
            return EngineState.NO_DATA_SOURCE
        return EngineState.READY

    def session_status(self, at: datetime) -> tuple[bool, str]:
        """(open?, reason). Holidays and early closes come from the static calendar."""
        from alodbe.markets.calendars import session_window

        session = self.spec.session
        if session is None:
            return True, "24_7"
        tz = ZoneInfo(self.spec.timezone)
        local = at.astimezone(tz)
        if local.weekday() not in session.weekdays:
            return False, "weekend"
        window = session_window(self.id, tz, local.date(), session.open, session.close)
        if window is None:
            from alodbe.markets.calendars import CALENDARS

            calendar = CALENDARS.get(self.id)
            if calendar is not None:
                return False, calendar.status(local.date())[1]
            return False, "closed"
        if not window[0] <= at < window[1]:
            return False, "outside_regular_hours"
        return True, "regular_session"

    def is_session_open(self, at: datetime) -> bool:
        return self.session_status(at)[0]

    # --- validation --------------------------------------------------------
    def normalize_symbol(self, symbol: str) -> str:
        sym = symbol.strip().upper()
        if not sym:
            raise OrderValidationError("symbol is required")
        return sym

    def validate_order(self, order: OrderRequest) -> OrderRequest:
        assert_paper_mode(order.mode, context=f"{self.id} order {order.symbol}")
        if order.side not in ("buy", "sell"):
            raise OrderValidationError("side must be 'buy' or 'sell'")
        if order.order_type != "market":
            raise OrderValidationError("only market orders are supported in FOUNDATION")
        if order.quantity <= 0:
            raise OrderValidationError("quantity must be positive")
        if order.price <= 0:
            raise OrderValidationError("price must be positive")
        if not order.price_source.strip():
            raise OrderValidationError("price_source is required (where the price came from)")
        if order.quantity < self.spec.min_quantity:
            raise OrderValidationError(f"quantity below minimum {self.spec.min_quantity}")
        if not self.spec.allow_fractional and order.quantity != order.quantity.to_integral_value():
            raise OrderValidationError(f"{self.spec.name} requires whole-share quantities")
        if (order.quantity % self.spec.quantity_step) != 0:
            raise OrderValidationError(f"quantity must be a multiple of {self.spec.quantity_step}")
        return OrderRequest(
            symbol=self.normalize_symbol(order.symbol),
            side=order.side,
            quantity=order.quantity,
            price=order.price,
            price_source=order.price_source.strip(),
            order_type=order.order_type,
            mode=order.mode,
        )

    def describe(self, at: datetime) -> dict[str, object]:
        s = self.spec
        return {
            "id": s.id,
            "name": s.name,
            "asset_class": s.asset_class.value,
            "quote_currency": s.quote_currency,
            "timezone": s.timezone,
            "is_24_7": s.is_24_7,
            "session": None
            if s.session is None
            else {
                "open": s.session.open.isoformat(),
                "close": s.session.close.isoformat(),
                "weekdays": list(s.session.weekdays),
            },
            "session_open_now": self.is_session_open(at),
            "session_reason": self.session_status(at)[1],
            "supports_short": s.supports_short,
            "max_leverage": str(s.max_leverage),
            "min_quantity": str(s.min_quantity),
            "quantity_step": str(s.quantity_step),
            "state": self.state().value,
            "trading_mode": "paper",
            "live_trading": False,
            "data_sources": [a.info.id for a in self._data_sources.for_market(s.id)]
            if self._data_sources
            else [],
            "notes": list(s.notes),
        }
