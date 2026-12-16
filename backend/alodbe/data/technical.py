"""Descriptive historical indicators calculated from closed, ordered bars."""

from decimal import Decimal

from alodbe.data.base import Candle

ZERO = Decimal(0)


def _mean(values: list[Decimal]) -> Decimal:
    return sum(values, ZERO) / len(values)


def summarize(bars: list[Candle]) -> dict:
    if len(bars) < 2:
        return {}
    closes = [bar.close for bar in bars]
    changes = [current - previous for previous, current in zip(closes, closes[1:], strict=False)]
    window = changes[-14:]
    gain = sum(max(change, ZERO) for change in window)
    loss = sum(max(-change, ZERO) for change in window)
    rsi = Decimal(100) * gain / (gain + loss) if len(window) == 14 and gain + loss else None
    volume_base = _mean([bar.volume for bar in bars[-21:-1]]) if len(bars) >= 21 else None
    moving_average = _mean(closes[-20:]) if len(closes) >= 20 else None
    period = bars[-15:]
    typical = [(bar.high + bar.low + bar.close) / 3 for bar in period]
    positive = negative = ZERO
    for i in range(1, len(typical)):
        flow = typical[i] * period[i].volume
        if typical[i] > typical[i - 1]:
            positive += flow
        elif typical[i] < typical[i - 1]:
            negative += flow
    mfi = (
        Decimal(100) * positive / (positive + negative)
        if len(period) == 15 and positive + negative
        else None
    )
    obv = sum(
        bar.volume if delta > 0 else -bar.volume if delta < 0 else ZERO
        for bar, delta in zip(bars[1:], changes, strict=True)
    )
    ad = sum(
        (2 * bar.close - bar.high - bar.low) / (bar.high - bar.low) * bar.volume
        for bar in bars
        if bar.high > bar.low
    )
    typical_volume = sum(bar.volume for bar in bars)
    values = {
        "last_close": closes[-1],
        "sma20": moving_average,
        "return_1_pct": (closes[-1] / closes[-2] - 1) * 100,
        "return_20_pct": (closes[-1] / closes[-21] - 1) * 100 if len(closes) >= 21 else None,
        "relative_volume20": bars[-1].volume / volume_base if volume_base else None,
        "rsi14_simple": rsi,
        "mfi14": mfi,
        "obv_sample": obv,
        "accumulation_distribution_sample": ad,
        "vwap_typical_sample": sum(
            (bar.high + bar.low + bar.close) / 3 * bar.volume for bar in bars
        )
        / typical_volume
        if typical_volume
        else None,
        "breakout20": closes[-1] > max(bar.high for bar in bars[-21:-1])
        if len(bars) >= 21
        else None,
        "above_sma20": closes[-1] > moving_average if moving_average is not None else None,
    }
    return {
        key: str(value) if isinstance(value, Decimal) else value for key, value in values.items()
    }
