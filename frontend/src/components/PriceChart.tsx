import type { ChartBar } from "../api/types";

export interface TradeMarker { at: string; side: "entry" | "exit"; price: number }

function sma(values: number[], n: number): (number | null)[] {
  return values.map((_, i) => {
    if (i + 1 < n) return null;
    let sum = 0;
    for (let k = i + 1 - n; k <= i; k++) sum += values[k];
    return sum / n;
  });
}

/** Candlestick + volume + SMA20/50 + trade markers, drawn from stored history only. */
export function PriceChart({ bars, markers = [], title }: { bars: ChartBar[]; markers?: TradeMarker[]; title: string }) {
  if (bars.length < 2) return <p className="hint">Grafik için yeterli geçmiş veri yok.</p>;
  const W = 720;
  const H = 260;
  const VH = 60;
  const pad = 6;
  const o = bars.map((b) => Number(b.o));
  const h = bars.map((b) => Number(b.h));
  const l = bars.map((b) => Number(b.l));
  const c = bars.map((b) => Number(b.c));
  const v = bars.map((b) => Number(b.v));
  const hi = Math.max(...h);
  const lo = Math.min(...l);
  const vmax = Math.max(...v, 1);
  const step = (W - 2 * pad) / bars.length;
  const x = (i: number) => pad + i * step + step / 2;
  const y = (p: number) => pad + ((hi - p) / (hi - lo || 1)) * (H - 2 * pad);
  const line = (vals: (number | null)[]) =>
    vals.map((p, i) => (p === null ? "" : `${x(i).toFixed(1)},${y(p).toFixed(1)}`)).filter(Boolean).join(" ");
  const times = bars.map((b) => b.t);
  return (
    <figure className="price-chart">
      <svg viewBox={`0 0 ${W} ${H + VH}`} role="img" aria-label={title} preserveAspectRatio="none">
        {bars.map((b, i) => {
          const up = c[i] >= o[i];
          return (
            <g key={b.t} className={up ? "candle up" : "candle down"}>
              <line x1={x(i)} x2={x(i)} y1={y(h[i])} y2={y(l[i])} />
              <rect x={x(i) - step * 0.35} width={Math.max(step * 0.7, 1)} y={y(Math.max(o[i], c[i]))} height={Math.max(Math.abs(y(o[i]) - y(c[i])), 1)} />
              <rect className="volume" x={x(i) - step * 0.35} width={Math.max(step * 0.7, 1)} y={H + VH - (v[i] / vmax) * (VH - 4)} height={(v[i] / vmax) * (VH - 4)} />
            </g>
          );
        })}
        <polyline className="sma fast" points={line(sma(c, 20))} />
        <polyline className="sma slow" points={line(sma(c, 50))} />
        {markers.map((m) => {
          const i = times.findIndex((t) => t >= m.at);
          if (i < 0) return null;
          return <circle key={`${m.side}-${m.at}`} className={`marker ${m.side}`} cx={x(i)} cy={y(m.price)} r={4} />;
        })}
      </svg>
      <figcaption className="hint">{title} · SMA20 / SMA50 · Geçmiş veri; anlık işlem fiyatı değildir.</figcaption>
    </figure>
  );
}

/** Small line chart for an equity curve. */
export function EquityChart({ points, title }: { points: [string, string][]; title: string }) {
  if (points.length < 2) return <p className="hint">Özsermaye eğrisi için yeterli nokta yok.</p>;
  const W = 720;
  const H = 140;
  const vals = points.map((p) => Number(p[1]));
  const hi = Math.max(...vals);
  const lo = Math.min(...vals);
  const pts = vals
    .map((v, i) => `${((i / (vals.length - 1)) * (W - 8) + 4).toFixed(1)},${(4 + ((hi - v) / (hi - lo || 1)) * (H - 8)).toFixed(1)}`)
    .join(" ");
  return (
    <figure className="price-chart">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={title} preserveAspectRatio="none">
        <polyline className="equity-line" points={pts} />
      </svg>
      <figcaption className="hint">{title}</figcaption>
    </figure>
  );
}
