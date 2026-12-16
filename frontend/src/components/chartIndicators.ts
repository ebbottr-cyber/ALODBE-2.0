import type { ChartBar } from "../api/types";

type Series = (number | null)[];

function sma(values: number[], length: number): Series {
  let running = 0;
  return values.map((value, index) => {
    running += value - (index >= length ? values[index - length] : 0);
    return index + 1 >= length ? running / length : null;
  });
}

function smooth(values: Series, length: number, alpha: number): Series {
  let count = 0;
  let seed = 0;
  let prior: number | null = null;
  return values.map(value => {
    if (value === null) return null;
    if (prior === null) {
      seed += value;
      if (++count < length) return null;
      prior = seed / length;
    } else {
      prior += alpha * (value - prior);
    }
    return prior;
  });
}

export function chartIndicators(history: ChartBar[]) {
  const closes = history.map(bar => Number(bar.c));
  const sma20 = sma(closes, 20);
  const sma50 = sma(closes, 50);
  const ema20 = smooth(closes, 20, 2 / 21);
  const bands = sma20.map((mean, index) => {
    if (mean === null) return null;
    const sample = closes.slice(index - 19, index + 1);
    const deviation = Math.sqrt(sample.reduce((sum, value) => sum + (value - mean) ** 2, 0) / 20);
    return { upper: mean + 2 * deviation, lower: mean - 2 * deviation };
  });
  const fast = smooth(closes, 12, 2 / 13);
  const slow = smooth(closes, 26, 2 / 27);
  const macd = fast.map((value, index) => {
    const reference = slow[index];
    return value === null || reference === null ? null : value - reference;
  });
  const macdSignal = smooth(macd, 9, 2 / 10);
  const changes = closes.map((close, index) => index ? close - closes[index - 1] : null);
  const gains = smooth(changes.map(value => value === null ? null : Math.max(value, 0)), 14, 1 / 14);
  const losses = smooth(changes.map(value => value === null ? null : Math.max(-value, 0)), 14, 1 / 14);
  const rsi = gains.map((gain, index) => {
    const loss = losses[index];
    if (gain === null || loss === null) return null;
    if (loss === 0) return gain > 0 ? 100 : 50;
    return 100 - 100 / (1 + gain / loss);
  });
  const trueRange = history.map((bar, index) => {
    const high = Number(bar.h), low = Number(bar.l);
    if (!index) return high - low;
    return Math.max(high - low, Math.abs(high - closes[index - 1]), Math.abs(low - closes[index - 1]));
  });
  return {
    sma20, sma50, ema20,
    upper: bands.map(band => band?.upper ?? null),
    lower: bands.map(band => band?.lower ?? null),
    rsi, macd, macdSignal, atr: smooth(trueRange, 14, 1 / 14),
  };
}
