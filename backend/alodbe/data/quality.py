"""Structural checks and conservative gap diagnostics for observed historical bars."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from alodbe.data.base import Candle, Timeframe
from alodbe.markets.base import MarketEngine

DURATIONS = {
    Timeframe.M1: timedelta(minutes=1),
    Timeframe.M5: timedelta(minutes=5),
    Timeframe.M15: timedelta(minutes=15),
    Timeframe.H1: timedelta(hours=1),
    Timeframe.H4: timedelta(hours=4),
    Timeframe.D1: timedelta(days=1),
}


@dataclass(frozen=True, slots=True)
class QualityReport:
    rows: int
    first_open: str | None
    last_open: str | None
    invalid_rows: int
    duplicate_rows: int
    out_of_order_rows: int
    unclosed_rows: int
    candidate_missing_bars: int
    irregular_intervals: int
    gap_scope: str

    @property
    def structurally_valid(self) -> bool:
        return self.rows > 0 and not (
            self.invalid_rows or self.duplicate_rows or self.out_of_order_rows or self.unclosed_rows
        )


def assess_candles(
    candles: Sequence[Candle],
    symbol: str,
    timeframe: Timeframe,
    now: datetime,
    engine: MarketEngine | None = None,
    *,
    close_at: Callable[[datetime], datetime] | None = None,
) -> QualityReport:
    if now.utcoffset() is None:
        raise ValueError("quality_clock_must_be_timezone_aware")
    now = now.astimezone(UTC)
    duration = DURATIONS[timeframe]
    invalid = duplicates = out_of_order = unclosed = gaps = irregular = 0
    seen: set[datetime] = set()
    times: list[datetime] = []
    previous: datetime | None = None
    tz = ZoneInfo(engine.spec.timezone) if engine is not None else UTC
    gap_scope = "not_assessed_daily_or_unscoped"
    if engine is not None and timeframe is not Timeframe.D1:
        gap_scope = "between_observations_24h" if engine.spec.is_24_7 else "same_regular_session"

    for candle in candles:
        prices = (candle.open, candle.high, candle.low, candle.close)
        valid = (
            candle.symbol == symbol
            and candle.timeframe == timeframe
            and candle.open_time.utcoffset() is not None
            and all(p.is_finite() and p > 0 for p in prices)
            and candle.volume.is_finite()
            and candle.volume >= 0
        )
        if not valid:
            invalid += 1
            continue
        stamp = candle.open_time.astimezone(UTC)
        times.append(stamp)
        if stamp in seen:
            duplicates += 1
        seen.add(stamp)
        if (close_at(stamp) if close_at else stamp + duration) > now:
            unclosed += 1
        if previous is not None:
            delta = stamp - previous
            if delta < timedelta(0):
                out_of_order += 1
            if delta > timedelta(0) and engine is not None and timeframe is not Timeframe.D1:
                same_session = engine.spec.is_24_7 or (
                    previous.astimezone(tz).date() == stamp.astimezone(tz).date()
                    and engine.is_session_open(previous)
                    and engine.is_session_open(stamp)
                )
                if same_session:
                    if delta % duration:
                        irregular += 1
                    else:
                        gaps += max(0, delta // duration - 1)
        previous = stamp

    return QualityReport(
        rows=len(candles),
        first_open=min(times).isoformat() if times else None,
        last_open=max(times).isoformat() if times else None,
        invalid_rows=invalid,
        duplicate_rows=duplicates,
        out_of_order_rows=out_of_order,
        unclosed_rows=unclosed,
        candidate_missing_bars=gaps,
        irregular_intervals=irregular,
        gap_scope=gap_scope,
    )
