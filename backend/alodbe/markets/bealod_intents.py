"""Size-specific USD quote and paper intent contract; no exchange orders."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from alodbe.data.base import DataSourceError
from alodbe.data.quotes import ExecutionQuote, validate_quote
from alodbe.markets.base import OrderRequest
from alodbe.markets.bealod_strategy import (
    LEGACY_BUDGET_USD,
    LEGACY_FEE,
    LEGACY_SLIPPAGE,
    MAX_OBSERVATION_AGE,
)


@dataclass(frozen=True, slots=True)
class SizedPoolQuote:
    mint: str
    pair_address: str
    quote_mint: str
    side: str
    quantity: Decimal
    average_price_usd: Decimal
    observed_at: datetime
    source_id: str
    quote_ref: str
    currency: str = "USD"

    def paper_price(self) -> Decimal:
        direction = 1 if self.side == "buy" else -1
        return self.average_price_usd * (1 + direction * LEGACY_SLIPPAGE)


def entry_intent_key(mint: str, signal_at: datetime) -> str:
    return f"buy:{mint}:{signal_at.astimezone(UTC).isoformat()}"


@dataclass(frozen=True, slots=True)
class BealodPaperIntent:
    quote: SizedPoolQuote
    expected_quantity: Decimal
    signal_at: datetime | None
    reason: str

    def key(self) -> str:
        q = self.quote
        if q.side == "buy" and self.signal_at is not None:
            return entry_intent_key(q.mint, self.signal_at)
        return f"sell:{q.mint}:{q.source_id}:{q.quote_ref}"

    def validate(self, now: datetime) -> tuple[OrderRequest, ExecutionQuote]:
        q = self.quote
        if q.currency != "USD" or q.side not in ("buy", "sell"):
            raise DataSourceError("bealod_quote_currency_or_side_mismatch")
        if (
            not q.source_id.strip()
            or q.source_id.lower().startswith("dexscreener")
            or q.source_id != q.source_id.strip()
            or not q.quote_ref.strip()
            or len(q.quote_ref) > 200
            or len(q.source_id) > 100
        ):
            raise DataSourceError("bealod_size_quote_provenance_required")
        alphabet = set("123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz")
        for value in (q.mint, q.pair_address, q.quote_mint):
            if not 32 <= len(value) <= 44 or not set(value) <= alphabet:
                raise DataSourceError("bealod_invalid_quote_identity")
        if q.mint == q.quote_mint:
            raise DataSourceError("bealod_invalid_quote_identity")
        if (
            not q.quantity.is_finite()
            or q.quantity <= 0
            or not q.average_price_usd.is_finite()
            or q.average_price_usd <= 0
            or not self.expected_quantity.is_finite()
            or self.expected_quantity < 0
        ):
            raise DataSourceError("bealod_invalid_size_or_price")
        if q.side == "buy":
            if self.expected_quantity != 0 or self.reason != "LONG_BIAS":
                raise DataSourceError("bealod_entry_requires_flat_position")
            if self.signal_at is None or self.signal_at.utcoffset() is None:
                raise DataSourceError("bealod_signal_timestamp_required")
            signal_age = (now - self.signal_at).total_seconds()
            if not 0 <= signal_age <= MAX_OBSERVATION_AGE.total_seconds() + 360:
                raise DataSourceError("bealod_entry_signal_expired")
        elif self.expected_quantity != q.quantity or self.reason not in (
            "TAKE_PROFIT",
            "STOP_LOSS",
            "FLAT_BIAS",
        ):
            raise DataSourceError("bealod_exit_requires_full_position")
        if self.signal_at is not None and self.signal_at.utcoffset() is None:
            raise DataSourceError("bealod_signal_timestamp_required")
        price = q.paper_price()
        execution = ExecutionQuote(
            "bealod_solana",
            q.mint,
            q.side,
            price,
            q.quantity,
            q.observed_at,
            q.source_id,
        )
        validate_quote(execution, "bealod_solana", q.mint, q.side, q.quantity, now)
        if q.side == "buy" and q.quantity * price * (1 + LEGACY_FEE) > LEGACY_BUDGET_USD:
            raise DataSourceError("bealod_entry_budget_exceeded")
        order = OrderRequest(q.mint, q.side, q.quantity, price, q.source_id)
        return order, execution
