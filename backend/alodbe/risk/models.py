"""Risk limit models (per market) and the account snapshot the risk manager evaluates."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, Field


class RiskLimits(BaseModel):
    """Per-market limits. Values are in the account's quote currency."""

    trading_enabled: bool = True
    max_order_notional: Decimal = Field(default=Decimal("1000"), gt=0)
    max_position_notional: Decimal = Field(default=Decimal("5000"), gt=0)
    max_leverage: Decimal = Field(default=Decimal("1"), gt=0)
    max_open_positions: int = Field(default=5, ge=1)
    max_daily_loss: Decimal = Field(default=Decimal("250"), gt=0)
    allow_short: bool = False
    enforce_session: bool = True
    #: Total gross exposure of *all* paper accounts of this market.
    max_market_exposure: Decimal = Field(default=Decimal("10000"), gt=0)
    #: Equity drop from the account's recorded peak, in percent.
    max_drawdown_pct: Decimal = Field(default=Decimal("20"), gt=0, le=100)
    #: Other open positions must have a mark (fill or quote) at most this old.
    max_mark_age_hours: int = Field(default=96, ge=1, le=24 * 30)


@dataclass(frozen=True, slots=True)
class PositionView:
    symbol: str
    quantity: Decimal  # signed: >0 long, <0 short
    last_price: Decimal

    @property
    def notional(self) -> Decimal:
        return abs(self.quantity) * self.last_price


@dataclass(frozen=True, slots=True)
class AccountSnapshot:
    account_id: int
    cash: Decimal
    positions: tuple[PositionView, ...]
    realized_today: Decimal  # realized PnL minus fees since the market's local midnight
    #: Equity (marked, unrealized included) at the first risk observation of the local day.
    day_start_equity: Decimal | None = None
    #: Highest recorded equity of the account (starts at the initial balance).
    peak_equity: Decimal | None = None
    #: Oldest mark among open positions other than the one being traded.
    oldest_other_mark_at: datetime | None = None

    @property
    def daily_pnl(self) -> Decimal:
        """Equity change since day start (realized + unrealized + fees); realized fallback."""
        if self.day_start_equity is None:
            return self.realized_today
        return self.equity - self.day_start_equity

    @property
    def equity(self) -> Decimal:
        return self.cash + sum((p.quantity * p.last_price for p in self.positions), Decimal(0))

    @property
    def gross_exposure(self) -> Decimal:
        return sum((p.notional for p in self.positions), Decimal(0))

    def position(self, symbol: str) -> PositionView | None:
        return next((p for p in self.positions if p.symbol == symbol), None)


@dataclass(frozen=True, slots=True)
class MarketExposure:
    """All paper accounts of one market, excluding the ordering account's traded symbol."""

    open_positions: int
    gross_exposure: Decimal


@dataclass(frozen=True, slots=True)
class RiskDecision:
    approved: bool
    reasons: tuple[str, ...] = ()

    @classmethod
    def ok(cls) -> RiskDecision:
        return cls(True)
