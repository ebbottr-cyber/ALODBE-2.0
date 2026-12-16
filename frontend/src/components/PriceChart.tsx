import { useState } from "react";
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
export function PriceChart({ bars: history, markers = [], title }: { bars: ChartBar[]; markers?: TradeMarker[]; title: string }) {
  const [mode, setMode] = useState("candles");
  const [windowSize, setWindowSize] = useState(history.length);
  const [offset, setOffset] = useState(0);
  const [active, setActive] = useState<number | null>(null);
  const [expanded, setExpanded] = useState(false);
  const end = history.length - offset;
  const raw = history.slice(Math.max(0, end - windowSize), end);
  let previousOpen = 0;
  let previousClose = 0;
  const bars = mode === "heikin" ? raw.map((bar, index) => {
    const open = Number(bar.o), high = Number(bar.h), low = Number(bar.l), close = Number(bar.c);
    const nextOpen = index === 0 ? (open + close) / 2 : (previousOpen + previousClose) / 2;
    const nextClose = (open + high + low + close) / 4;
    previousOpen = nextOpen;
    previousClose = nextClose;
    return { ...bar, o: String(nextOpen), c: String(nextClose),
      h: String(Math.max(high, nextOpen, nextClose)), l: String(Math.min(low, nextOpen, nextClose)) };
  }) : raw;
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
  const closeLine = line(c);
  const lowerBound = H - pad;
  const color = "var(--accent)";
  const cursor = active === null ? undefined : bars[active];
  const activeIndex = cursor ? active : null;

  function resize(delta: number) {
    const count = Math.max(Math.min(10, history.length), Math.min(history.length, windowSize + delta));
    setWindowSize(count);
    setOffset(Math.min(offset, history.length - count));
    setActive(null);
  }
  return (
    <figure className={expanded ? "price-chart chart-expanded" : "price-chart"}>
      <div className="form-row chart-tools">
        <label>Grafik türü <select value={mode} onChange={event => setMode(event.target.value)}>
          <option value="candles">Mum</option><option value="line">Çizgi</option>
          <option value="area">Alan</option><option value="ohlc">OHLC</option>
          <option value="heikin">Heikin Ashi</option><option value="volume">Hacim</option>
        </select></label>
        <button type="button" className="secondary-button" onClick={() => resize(-20)} disabled={windowSize <= 10} aria-label="Yakınlaştır">+</button>
        <button type="button" className="secondary-button" onClick={() => resize(20)} disabled={windowSize >= history.length} aria-label="Uzaklaştır">−</button>
        <button type="button" className="secondary-button" onClick={() => setExpanded(value => !value)}>{expanded ? "Grafiği küçült" : "Grafiği genişlet"}</button>
      </div>
      {windowSize < history.length && <label>Mum aralığı
        <input type="range" min={0} max={history.length - windowSize} value={history.length - windowSize - offset}
          onChange={event => { setOffset(history.length - windowSize - Number(event.target.value)); setActive(null); }} />
      </label>}
      <svg viewBox={`0 0 ${W} ${H + VH}`} role="img" aria-label={title} preserveAspectRatio="none"
        onPointerMove={event => {
          const bounds = event.currentTarget.getBoundingClientRect();
          const i = Math.floor(((event.clientX - bounds.left) / bounds.width * W - pad) / step);
          setActive(Math.min(bars.length - 1, Math.max(0, i)));
        }} onPointerLeave={() => setActive(null)}>
        {mode === "area" && <polygon points={`${x(0)},${lowerBound} ${closeLine} ${x(bars.length - 1)},${lowerBound}`} fill={color} fillOpacity=".20" />}
        {(mode === "line" || mode === "area") && <polyline points={closeLine} fill="none" stroke={color} strokeWidth="2" />}
        {bars.map((b, i) => {
          const up = c[i] >= o[i];
          return (
            <g key={b.t} className={up ? "candle up" : "candle down"}>
              {["candles", "ohlc", "heikin"].includes(mode) && <line x1={x(i)} x2={x(i)} y1={y(h[i])} y2={y(l[i])} />}
              {(mode === "candles" || mode === "heikin") && <rect x={x(i) - step * 0.35} width={Math.max(step * 0.7, 1)} y={y(Math.max(o[i], c[i]))} height={Math.max(Math.abs(y(o[i]) - y(c[i])), 1)} />}
              {mode === "ohlc" && <>
                <line x1={x(i) - step * .34} x2={x(i)} y1={y(o[i])} y2={y(o[i])} />
                <line x1={x(i)} x2={x(i) + step * .34} y1={y(c[i])} y2={y(c[i])} />
              </>}
              <rect className="volume" x={x(i) - step * 0.35} width={Math.max(step * 0.7, 1)} y={H + VH - (v[i] / vmax) * (mode === "volume" ? H + VH - 4 : VH - 4)} height={(v[i] / vmax) * (mode === "volume" ? H + VH - 4 : VH - 4)} />
            </g>
          );
        })}
        {mode !== "volume" && mode !== "heikin" && <>
          <polyline className="sma fast" points={line(sma(history.map(b => Number(b.c)), 20).slice(end - bars.length, end))} />
          <polyline className="sma slow" points={line(sma(history.map(b => Number(b.c)), 50).slice(end - bars.length, end))} />
        </>}
        {mode !== "volume" && markers.map((m, index) => {
          const stamp = Date.parse(m.at);
          if (!Number.isFinite(stamp) || stamp < Date.parse(times[0]) || stamp > Date.parse(times.at(-1)!)) return null;
          const next = times.findIndex((t) => Date.parse(t) > stamp);
          const i = next < 0 ? times.length - 1 : next - 1;
          if (i < 0) return null;
          return <circle key={`${m.side}-${m.at}-${index}`} className={`marker ${m.side}`} cx={x(i)} cy={y(m.price)} r={4} />;
        })}
        {activeIndex !== null && <>
          <line x1={x(activeIndex)} x2={x(activeIndex)} y1="0" y2={H + VH} stroke="var(--muted)" strokeDasharray="4 4" />
          {mode !== "volume" && <line x1="0" x2={W} y1={y(c[activeIndex])} y2={y(c[activeIndex])} stroke="var(--muted)" strokeDasharray="4 4" />}
        </>}
      </svg>
      <figcaption className="hint">
        {title} · {(mode !== "volume" && mode !== "heikin") ? "SMA20 / SMA50 · " : ""}Geçmiş veri
        {cursor && <span className="chart-readout"> · {cursor.t} · O {cursor.o} · H {cursor.h} · L {cursor.l} · C {cursor.c} · V {cursor.v}</span>}
      </figcaption>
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
