"""ALODBE_TREND_V1: independent Binance USD-M trend strategy (not ETRE).

The original ETRE_LEVERAGED_TREND source is not available to this repository, so this
is a separately named, documented and tested rule. It is never presented as ETRE and
runs only when the operator selects it (``ALODBE_BINANCE_SIGNAL_SOURCE=alodbe_trend_v1``)
and activates the Binance paper worker.

Rule (closed candles only, default 1h):
* LONG  when EMA20 > EMA50 and the last close is above EMA20,
* SHORT when EMA20 < EMA50 and the last close is below EMA20,
* FLAT  otherwise (an open trade is closed by the worker as SIGNAL_EXIT).
Stop distance = 2 x ATR14 / close, clamped to [0.5 %, 6 %]; take profit = 2 x stop.
Leverage = configured value (default 2) capped so that the stop is hit well before an
isolated-margin liquidation: stop x 1.5 + maintenance margin (1 %) <= 1 / leverage.
Bars come from the central candle store (Binance public klines); a bar is never used
as an execution price, entries and exits use the live book ticker.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import ROUND_FLOOR, Decimal

from alodbe.auto.signals import Signal
from alodbe.core.clock import Clock
from alodbe.data.candles import SECONDS, BinanceKlines, CandleStore, IncrementalUpdater

STRATEGY_ID = "ALODBE_TREND_V1"
FAST, SLOW, ATR_PERIOD = 20, 50, 14
WARMUP_BARS = 200
MAINTENANCE_MARGIN = Decimal("0.01")
LIQUIDATION_BUFFER = Decimal("1.5")
MIN_STOP, MAX_STOP = Decimal("0.005"), Decimal("0.06")


def ema(values: list[Decimal], period: int) -> list[Decimal]:
    k = Decimal(2) / (period + 1)
    out = [sum(values[:period]) / period]
    for v in values[period:]:
        out.append(v * k + out[-1] * (1 - k))
    return out


def atr(highs, lows, closes, period: int) -> Decimal:
    trs = [
        max(h - lo, abs(h - pc), abs(lo - pc))
        for h, lo, pc in zip(highs[1:], lows[1:], closes[:-1], strict=True)
    ]
    value = sum(trs[:period]) / period
    for tr in trs[period:]:
        value = (value * (period - 1) + tr) / period
    return value


def safe_leverage(stop_pct: Decimal, requested: Decimal) -> Decimal:
    """Highest whole leverage whose liquidation distance stays beyond the stop."""
    limit = (Decimal(1) / (stop_pct * LIQUIDATION_BUFFER + MAINTENANCE_MARGIN)).to_integral_value(
        rounding=ROUND_FLOOR
    )
    return max(Decimal(0), min(requested, limit))


def evaluate(bars, symbol: str, leverage: Decimal) -> Signal:
    closes = [b.close for b in bars]
    signal_at = datetime.fromtimestamp(bars[-1].close_time, UTC)
    fast, slow = ema(closes, FAST)[-1], ema(closes, SLOW)[-1]
    last = closes[-1]
    stop = 2 * atr([b.high for b in bars], [b.low for b in bars], closes, ATR_PERIOD) / last
    stop = min(max(stop, MIN_STOP), MAX_STOP)
    lev = safe_leverage(stop, leverage)
    if fast > slow and last > fast:
        direction, regime = "long", "trend_up"
    elif fast < slow and last < fast:
        direction, regime = "short", "trend_down"
    else:
        direction, regime = "flat", "range"
    if direction != "flat" and lev < 1:
        return Signal(symbol, "hold", "liquidation_risk_too_close_to_stop", signal_at, regime)
    return Signal(
        symbol,
        direction,  # type: ignore[arg-type]
        f"ema{FAST}{'>' if fast > slow else '<='}ema{SLOW}",
        signal_at,
        regime,
        stop_pct=stop.quantize(Decimal("0.0001")),
        take_pct=(2 * stop).quantize(Decimal("0.0001")),
        leverage=max(lev, Decimal(1)),
        trail_pct=stop.quantize(Decimal("0.0001")) if direction != "flat" else None,
        score=((fast - slow) / last).quantize(Decimal("0.000001")),
    )


class BinanceTrendSignals:
    strategy_id = STRATEGY_ID

    def __init__(
        self,
        store: CandleStore,
        source: BinanceKlines | None,
        clock: Clock,
        symbols: tuple[str, ...],
        timeframe: str = "1h",
        leverage: Decimal = Decimal(2),
    ) -> None:
        self._store = store
        self._source = source
        self._updater = IncrementalUpdater(store, clock)
        self._clock = clock
        self._symbols = symbols
        self.timeframe = timeframe
        self._leverage = leverage

    def preflight(self) -> str | None:
        if self._source is None:
            return "binance_klines_source_not_approved"
        if not self._symbols:
            return "auto_paper_universe_not_configured"
        return None

    def universe(self) -> tuple[str, ...]:
        return self._symbols

    def _bars(self, symbol: str):
        key = (BinanceKlines.source_id, "binance_futures", symbol, self.timeframe)
        step = SECONDS[self.timeframe]
        now = int(self._clock.now().timestamp())
        last = self._store.latest_open_time(*key)
        # Fetch only when a newer bar can have closed (one request per bar per symbol).
        if self._source is not None and (last is None or now >= last + 2 * step):
            self._updater.sync(self._source, symbol, self.timeframe, limit=WARMUP_BARS + 100)
        return self._store.bars(*key, limit=WARMUP_BARS + 100), now, step

    def signal(self, symbol: str, now: datetime) -> Signal:
        bars, now_s, step = self._bars(symbol)
        if len(bars) < WARMUP_BARS:
            return Signal(symbol, "hold", f"warmup_{len(bars)}_of_{WARMUP_BARS}", None, warmup=True)
        if now_s - bars[-1].close_time > 2 * step:
            return Signal(symbol, "hold", "closed_bars_not_current", None, stale=True)
        return evaluate(bars, symbol, self._leverage)


__all__ = ["STRATEGY_ID", "BinanceTrendSignals", "evaluate", "safe_leverage"]
