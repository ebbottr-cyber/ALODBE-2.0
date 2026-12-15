"""Causal, observation-only BEALOD SMA 3/5 research strategy.

Adapted from the user's legacy solana_paper_core.py, not an execution provider.
Observations never serve as execution quotes, including for new USD paper accounts.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Literal

from alodbe.data.solana_observations import PoolObservation

STRATEGY_ID = "BEALOD_SMA3_5_OBSERVATION_V2"
MAX_OBSERVATION_AGE = timedelta(seconds=240)
MIN_INTERVAL = timedelta(seconds=30)
MAX_INTERVAL = timedelta(seconds=360)
MIN_OBSERVATIONS = 6
MAX_OBSERVATIONS = 10
MAX_OPEN_POSITIONS = 5
LEGACY_BUDGET_USD = Decimal("100")
LEGACY_TAKE_PROFIT = Decimal("0.08")
LEGACY_STOP_LOSS = Decimal("0.05")
LEGACY_FEE = Decimal("0.003")
LEGACY_SLIPPAGE = Decimal("0.005")


@dataclass(frozen=True, slots=True)
class ObservationDecision:
    state: Literal["LONG_BIAS", "FLAT_BIAS", "HOLD"]
    reason: str
    observations: int
    signal_at: datetime | None = None
    observed_at: datetime | None = None
    sma3_usd: Decimal | None = None
    sma5_usd: Decimal | None = None
    executable: bool = False


def pool_key(observation: PoolObservation) -> tuple[str, str, str]:
    return observation.mint, observation.pair_address, observation.quote_mint


def assess(observations: Sequence[PoolObservation], now: datetime) -> ObservationDecision:
    """Six observations minimum; newest sample is never used as a signal input.

    This is a research signal about retrieved USD observations. The source
    publisher timestamp, pool liquidity at trade size, and fill price are not
    verified. Neither directional result authorizes an order.
    """
    count = len(observations)

    def hold(reason: str) -> ObservationDecision:
        return ObservationDecision("HOLD", reason, count)

    if count < MIN_OBSERVATIONS:
        return hold("WARMUP")
    if now.utcoffset() is None:
        return hold("INVALID_CLOCK")
    tail = observations[-MAX_OBSERVATIONS:]
    key = pool_key(tail[0])
    prices: list[Decimal] = []
    times: list[datetime] = []
    for item in tail:
        if pool_key(item) != key or item.source_id != "dexscreener_solana_pools":
            return hold("MIXED_POOL_OR_SOURCE")
        if item.executable or item.retrieved_at.utcoffset() is None:
            return hold("INVALID_OBSERVATION")
        price = item.price_usd
        if price is None or not price.is_finite() or price <= 0:
            return hold("INVALID_USD_PRICE")
        prices.append(price)
        times.append(item.retrieved_at.astimezone(UTC))
    age = now.astimezone(UTC) - times[-1]
    if age < timedelta(0) or age > MAX_OBSERVATION_AGE:
        return hold("STALE_OR_FUTURE")
    intervals = [b - a for a, b in zip(times, times[1:], strict=False)]
    if any(not MIN_INTERVAL <= delta <= MAX_INTERVAL for delta in intervals):
        return hold("IRREGULAR_OBSERVATIONS")

    # The latest sample is held out of all directional and volatility features.
    prior = prices[:-1]
    moves = [abs(b / a - 1) for a, b in zip(prior, prior[1:], strict=False)]
    if max(moves) > Decimal("0.05") or sum(moves) / len(moves) > Decimal("0.03"):
        return hold("VOLATILE")
    sma3 = sum(prior[-3:]) / 3
    sma5 = sum(prior[-5:]) / 5
    state = "LONG_BIAS" if sma3 > sma5 else "FLAT_BIAS"
    return ObservationDecision(
        state,
        "SMA3_ABOVE_SMA5" if state == "LONG_BIAS" else "SMA3_NOT_ABOVE_SMA5",
        count,
        times[-2],
        times[-1],
        sma3,
        sma5,
    )
