"""Risk limit models (per market) and the account snapshot the risk manager evaluates."""

from __future__ import annotations

from dataclasses import dataclass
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

    @property
    def equity(self) -> Decimal:
        return self.cash + sum((p.quantity * p.last_price for p in self.positions), Decimal(0))

    @property
    def gross_exposure(self) -> Decimal:
        return sum((p.notional for p in self.positions), Decimal(0))

    def position(self, symbol: str) -> PositionView | None:
        return next((p for p in self.positions if p.symbol == symbol), None)


@dataclass(frozen=True, slots=True)
class RiskDecision:
    approved: bool
    reasons: tuple[str, ...] = ()

    @classmethod
    def ok(cls) -> RiskDecision:
        return cls(True)
