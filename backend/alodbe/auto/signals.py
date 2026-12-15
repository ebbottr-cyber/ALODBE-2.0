"""Strategy signal contract shared by the auto-paper workers, and the equity baseline.

The equity baseline is the existing EQUITY_SMA20_50_BASELINE_V1 rule, unchanged:
long while SMA20 > SMA50 of *closed* daily bars, flat otherwise. Daily bars only
produce the signal; execution prices always come from a fresh live quote.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal, Protocol
from zoneinfo import ZoneInfo

from alodbe.data.base import AdapterState, Candle, DataSourceError, Timeframe
from alodbe.data.quality import assess_candles
from alodbe.data.registry import DataSourceRegistry
from alodbe.markets.base import MarketEngine
from alodbe.markets.calendars import last_close_before
from alodbe.markets.equity_research import FAST, SLOW, STRATEGY_ID

Direction = Literal["long", "short", "flat", "hold"]


@dataclass(frozen=True, slots=True)
class Signal:
    symbol: str
    direction: Direction
    reason: str
    signal_at: datetime | None
    regime: str | None = None
    stop_pct: Decimal = Decimal("0.06")
    take_pct: Decimal = Decimal("0.12")
    leverage: Decimal = Decimal(1)
    warmup: bool = False
    stale: bool = False


class SignalSource(Protocol):
    strategy_id: str

    def preflight(self) -> str | None: ...

    def universe(self) -> tuple[str, ...]: ...

    def signal(self, symbol: str, now: datetime) -> Signal: ...


#: A daily move this large between consecutive bars is treated as a possible
#: split/dividend adjustment issue: no new signal until the data is reviewed.
CORPORATE_ACTION_JUMP = Decimal("0.40")


class EquitySmaSignals:
    """SMA20/50 on closed daily bars from operator-permitted local history."""

    strategy_id = STRATEGY_ID

    def __init__(
        self,
        engine: MarketEngine,
        data: DataSourceRegistry,
        symbols: tuple[str, ...],
        adapter_ids: tuple[str, ...] | None = None,
    ) -> None:
        self._engine = engine
        self._data = data
        self._symbols = symbols
        # V131 archives are research-only and never feed a live signal.
        self._adapter_ids = adapter_ids or (f"updates_{engine.id}", f"csv_{engine.id}")

    def preflight(self) -> str | None:
        if not self._symbols:
            return "auto_paper_universe_not_configured"
        return None

    def universe(self) -> tuple[str, ...]:
        return self._symbols

    def _bars(self, symbol: str) -> tuple[list[Candle], str] | None:
        for adapter_id in self._adapter_ids:
            try:
                adapter = self._data.get(adapter_id)
            except KeyError:
                continue
            if adapter.health().state is not AdapterState.READY:
                continue
            try:
                bars = adapter.fetch_candles(symbol, Timeframe.D1, limit=SLOW * 4)
            except (DataSourceError, KeyError, ValueError):
                continue
            if bars:
                return list(bars), adapter_id
        return None

    def signal(self, symbol: str, now: datetime) -> Signal:
        loaded = self._bars(symbol)
        if loaded is None:
            return Signal(symbol, "hold", "daily_history_missing", None, warmup=True)
        bars, adapter_id = loaded
        session = self._engine.spec.session
        tz = ZoneInfo(self._engine.spec.timezone)
        if session is None:
            return Signal(symbol, "hold", "equity_session_required", None)
        last_close = last_close_before(
            self._engine.id, tz, now, session.open, session.close, session.weekdays
        )
        if last_close is None:
            return Signal(symbol, "hold", "calendar_coverage_expired", None, stale=True)
        completed = last_close.astimezone(tz).date()
        closed = [b for b in bars if b.open_time.astimezone(UTC).date() <= completed]
        if len(closed) < SLOW + 1:
            return Signal(symbol, "hold", "WARMUP_INSUFFICIENT_CLOSED_DAILY_BARS", None, True)
        tail = closed[-(SLOW + 1) :]
        quality = assess_candles(tail, symbol, Timeframe.D1, now, self._engine)
        if not quality.structurally_valid:
            return Signal(symbol, "hold", "daily_history_quality_rejected", None)
        if tail[-1].open_time.astimezone(UTC).date() != completed:
            return Signal(symbol, "hold", "daily_bars_not_current", None, stale=True)
        for prev, cur in zip(tail, tail[1:], strict=False):
            if abs(cur.close / prev.close - 1) >= CORPORATE_ACTION_JUMP:
                return Signal(symbol, "hold", "corporate_action_review_required", None)
        closes = [b.close for b in tail]
        sma_fast = sum(closes[-FAST:]) / FAST
        sma_slow = sum(closes[-SLOW:]) / SLOW
        momentum = closes[-1] / closes[-FAST] - 1
        if sma_fast > sma_slow:
            regime = "trend_up" if momentum > 0 else "trend_up_weakening"
            direction: Direction = "long"
            reason = "SMA20_ABOVE_SMA50"
        else:
            regime = "trend_down" if momentum < 0 else "range"
            direction = "flat"
            reason = "SMA20_NOT_ABOVE_SMA50"
        return Signal(
            symbol,
            direction,
            f"{reason}:{adapter_id}",
            tail[-1].open_time.astimezone(UTC),
            regime=regime,
        )


def sma(values: Sequence[Decimal], n: int) -> Decimal:
    return sum(values[-n:]) / n


__all__ = ["EquitySmaSignals", "Signal", "SignalSource"]
