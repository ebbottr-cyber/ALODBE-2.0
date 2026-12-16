import { describe, expect, it } from "vitest";
import { chartIndicators } from "../components/chartIndicators";

const bars = (closes: number[]) => closes.map((close, index) => ({
  t: String(index), o: String(close), h: String(close + 1),
  l: String(close - 1), c: String(close), v: "1",
}));

describe("historical chart indicators", () => {
  it("does not emit indicator points before the warmup window", () => {
    const output = chartIndicators(bars(Array.from({ length: 60 }, (_, i) => i + 10)));
    expect(output.ema20[18]).toBeNull();
    expect(output.ema20[19]).toBe(19.5);
    expect(output.rsi[13]).toBeNull();
    expect(output.rsi[14]).toBe(100);
    expect(output.macdSignal[32]).toBeNull();
    expect(output.macdSignal[33]).toBeCloseTo(7);
    expect(output.atr[13]).toBe(2);
  });

  it("keeps past points fixed when future observations are added", () => {
    const history = bars(Array.from({ length: 40 }, () => 20));
    const first = chartIndicators(history);
    const extended = chartIndicators([...history, ...bars([40, 45])]);
    expect(extended.rsi.slice(0, 40)).toEqual(first.rsi);
    expect(first.rsi.at(-1)).toBe(50);
    expect(first.upper.at(-1)).toBe(20);
    expect(first.lower.at(-1)).toBe(20);
  });
});
