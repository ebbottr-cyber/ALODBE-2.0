"""Strategy signal contract shared by the auto-paper workers, and the equity baseline.

The equity baseline is the existing EQUITY_SMA20_50_BASELINE_V1 rule, unchanged:
long while SMA20 > SMA50 of *closed* daily bars, flat otherwise. Daily bars only
produce the signal; execution prices always come from a fresh live quote.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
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
    #: Trailing distance as a fraction of the best price; None keeps a fixed stop.
    trail_pct: Decimal | None = None
    #: Strength of the signal in the strategy's own units (recorded, not traded on).
    score: Decimal | None = None


class SignalSource(Protocol):
    strategy_id: str

    def preflight(self) -> str | None: ...

    def universe(self) -> tuple[str, ...]: ...

    def signal(self, symbol: str, now: datetime) -> Signal: ...


SPLICE_TOLERANCE = Decimal("0.02")


class SpliceMismatch(Exception):
    pass


def v131_instrument_id(market_id: str, symbol: str, data: DataSourceRegistry) -> str | None:
    """V131 keeps venue-prefixed IDs for some markets (``XETR:SAP``, ``XBIST:THYAO``)."""
    try:
        adapter = data.get(f"v131_{market_id}")
    except KeyError:
        return None
    try:
        known = set(adapter.list_symbols())
    except (DataSourceError, OSError):
        return None
    from alodbe.data.v131_archive import V131_MARKETS

    venue = V131_MARKETS[market_id][1]
    for candidate in (symbol, f"{venue}:{symbol}"):
        if candidate in known:
            return candidate
    return None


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
        # Current bars come from operator update sources only. The V131 snapshot is
        # used solely as older warmup history before the first update bar; a signal
        # still needs the latest completed session's bar from an update source.
        self._adapter_ids = adapter_ids or (f"updates_{engine.id}", f"csv_{engine.id}")
        self._warmup_id: str | None = f"v131_{engine.id}" if adapter_ids is None else None
        self._instruments: dict[str, str | None] = {}

    def preflight(self) -> str | None:
        if not self._symbols:
            return "auto_paper_universe_not_configured"
        return None

    def universe(self) -> tuple[str, ...]:
        return self._symbols

    def _adapter_bars(self, adapter_id: str, symbol: str) -> list[Candle]:
        try:
            adapter = self._data.get(adapter_id)
        except KeyError:
            return []
        if adapter.health().state is not AdapterState.READY:
            return []
        try:
            return list(adapter.fetch_candles(symbol, Timeframe.D1, limit=SLOW * 4))
        except (DataSourceError, KeyError, ValueError):
            return []

    def _bars(self, symbol: str) -> tuple[list[Candle], str] | None:
        """Current daily bars from an update source, warmed up with V131 history.

        The V131 snapshot only fills dates *before* the first update bar (indicator
        warmup). Where both sources have the same day, closes must agree within 2 %;
        otherwise the splice (e.g. split-adjusted vs. unadjusted) is refused.
        """
        for adapter_id in self._adapter_ids:
            bars = self._adapter_bars(adapter_id, symbol)
            if not bars:
                continue
            if len(bars) > SLOW or self._warmup_id is None:
                return bars, adapter_id
            if symbol not in self._instruments:
                self._instruments[symbol] = v131_instrument_id(self._engine.id, symbol, self._data)
            instrument = self._instruments[symbol]
            history = self._adapter_bars(self._warmup_id, instrument) if instrument else []
            if not history:
                return bars, adapter_id
            first = bars[0].open_time.date()
            overlap = {b.open_time.date(): b.close for b in history}
            for bar in bars:
                ref = overlap.get(bar.open_time.date())
                if ref is not None and abs(bar.close / ref - 1) > SPLICE_TOLERANCE:
                    raise SpliceMismatch(symbol)
            # Same instrument under the snapshot's venue-prefixed ID.
            older = [replace(b, symbol=symbol) for b in history if b.open_time.date() < first]
            return older + bars, f"{adapter_id}+{self._warmup_id}_warmup"
        return None

    def signal(self, symbol: str, now: datetime) -> Signal:
        try:
            loaded = self._bars(symbol)
        except SpliceMismatch:
            return Signal(symbol, "hold", "history_splice_mismatch_review_required", None)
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
            trail_pct=Decimal("0.06") if direction == "long" else None,
            score=((sma_fast - sma_slow) / sma_slow).quantize(Decimal("0.000001")),
        )


def sma(values: Sequence[Decimal], n: int) -> Decimal:
    return sum(values[-n:]) / n


def universe_report(
    market_id: str, symbols: tuple[str, ...], data: DataSourceRegistry
) -> list[dict]:
    """Where each configured symbol has daily history (read-only, no prices)."""
    out = []
    for symbol in symbols:
        row: dict = {"symbol": symbol, "v131_instrument": None, "sources": {}}
        row["v131_instrument"] = v131_instrument_id(market_id, symbol, data)
        for adapter_id, sym in (
            (f"updates_{market_id}", symbol),
            (f"csv_{market_id}", symbol),
            (f"v131_{market_id}", row["v131_instrument"]),
        ):
            if sym is None:
                continue
            try:
                bars = data.get(adapter_id).fetch_candles(sym, Timeframe.D1, limit=SLOW * 4)
            except (KeyError, DataSourceError, ValueError):
                continue
            if bars:
                row["sources"][adapter_id] = {
                    "bars": len(bars),
                    "last_bar": bars[-1].open_time.date().isoformat(),
                }
        row["warmup_possible"] = sum(v["bars"] for v in row["sources"].values()) > SLOW
        row["current_bars_source"] = any(k.startswith(("updates_", "csv_")) for k in row["sources"])
        out.append(row)
    return out


__all__ = ["EquitySmaSignals", "Signal", "SignalSource", "universe_report"]
