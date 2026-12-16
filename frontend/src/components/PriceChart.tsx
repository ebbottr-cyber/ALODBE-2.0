import { useEffect, useMemo, useRef, useState } from "react";
import type { ChartBar } from "../api/types";
import { chartIndicators } from "./chartIndicators";

const PRICE_FORMAT = new Intl.NumberFormat("tr-TR", { maximumSignificantDigits: 7 });
const DATE_FORMAT = new Intl.DateTimeFormat("tr-TR", { day: "2-digit", month: "short", timeZone: "UTC" });
const TIME_FORMAT = new Intl.DateTimeFormat("tr-TR", { hour: "2-digit", minute: "2-digit", timeZone: "UTC" });

type DrawingMode = "trend" | "range";
type ChartPoint = { time: string; price: number };
type Drawing = { kind: DrawingMode; start: ChartPoint; end: ChartPoint };

export interface TradeMarker { at: string; side: "entry" | "exit"; price: number }

const OVERLAYS = {
  none: ["Kapalı", []],
  sma: ["SMA 20 / 50", ["sma20", "sma50"]],
  ema: ["EMA 20", ["ema20"]],
  bands: ["Bollinger 20", ["upper", "sma20", "lower"]],
} as const;

const INDICATORS = {
  none: ["Kapalı", []],
  rsi: ["RSI 14", ["rsi"]],
  macd: ["MACD 12 / 26 / 9", ["macd", "macdSignal"]],
  atr: ["ATR 14", ["atr"]],
} as const;

/** Chart and technical studies use only the returned candle history. */
export function PriceChart({ bars: history, markers = [], title }: { bars: ChartBar[]; markers?: TradeMarker[]; title: string }) {
  const [mode, setMode] = useState("candles");
  const [overlay, setOverlay] = useState<keyof typeof OVERLAYS>("sma");
  const [indicator, setIndicator] = useState<keyof typeof INDICATORS>("none");
  const studies = useMemo(() => chartIndicators(history), [history]);
  const [windowSize, setWindowSize] = useState(history.length);
  const [offset, setOffset] = useState(0);
  const [active, setActive] = useState<number | null>(null);
  const [expanded, setExpanded] = useState(false);
  const [tool, setTool] = useState<DrawingMode>();
  const [anchor, setAnchor] = useState<ChartPoint>();
  const [drawings, setDrawings] = useState<Drawing[]>([]);
  const plot = useRef<SVGSVGElement>(null);
  const [size, setSize] = useState({ width: 960, height: 420 });
  useEffect(() => {
    if (!plot.current || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      setSize({ width: Math.max(200, Math.round(width)), height: Math.max(210, Math.round(height)) });
    });
    observer.observe(plot.current);
    return () => observer.disconnect();
  }, []);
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
  const W = size.width;
  const VH = Math.round(size.height * .17);
  const H = size.height - VH - 26;
  const bottom = H + VH;
  const endX = W - (W < 550 ? 66 : 92);
  const pad = 12;
  const o = bars.map((b) => Number(b.o));
  const h = bars.map((b) => Number(b.h));
  const l = bars.map((b) => Number(b.l));
  const c = bars.map((b) => Number(b.c));
  const v = bars.map((b) => Number(b.v));
  const showOverlay = !["volume", "heikin"].includes(mode);
  const visible = (key: keyof typeof studies) => studies[key].slice(end - bars.length, end);
  const overlays = showOverlay ? OVERLAYS[overlay][1].map(key => visible(key)) : [];
  const overlayValues = overlays.flat().filter((value): value is number => value !== null);
  const max = Math.max(...h, ...overlayValues);
  const min = Math.min(...l, ...overlayValues);
  const margin = max > min ? (max - min) * .045 : max * .01;
  const hi = max + margin;
  const lo = min - margin;
  const vmax = Math.max(...v, 1);
  const step = (endX - pad) / bars.length;
  const x = (i: number) => pad + i * step + step / 2;
  const y = (p: number) => pad + ((hi - p) / (hi - lo || 1)) * (H - 2 * pad);
  const line = (vals: (number | null)[], scale = y) =>
    vals.map((p, i) => (p === null ? "" : `${x(i).toFixed(1)},${scale(p).toFixed(1)}`)).filter(Boolean).join(" ");
  const times = bars.map((b) => b.t);
  const closeLine = line(c);
  const lowerBound = H - pad;
  const color = "var(--accent)";
  const cursor = active === null ? undefined : bars[active];
  const activeIndex = cursor ? active : null;
  const indicatorSeries = INDICATORS[indicator][1].map(key => visible(key));
  const indicatorValues = indicatorSeries.flat().filter((value): value is number => value !== null);
  const indicatorMin = indicator === "rsi" ? 0 : Math.min(0, ...indicatorValues);
  const indicatorMax = indicator === "rsi" ? 100 : Math.max(0, ...indicatorValues);
  const indicatorY = (value: number) => 70 - ((value - indicatorMin) / (indicatorMax - indicatorMin || 1)) * 60;
  const quote = cursor ?? bars.at(-1)!;
  const axisSteps = W < 550 ? 3 : 5;
  const ticks = Array.from({ length: axisSteps + 1 }, (_, i) => hi - (hi - lo) * i / axisSteps);
  const xSteps = Math.min(bars.length - 1, W < 550 ? 2 : 5);
  const dateTicks = Array.from({ length: xSteps + 1 }, (_, i) => Math.round((bars.length - 1) * i / xSteps));
  const isIntraday = Date.parse(times.at(-1)!) - Date.parse(times[0]) < 86400000;
  const dateFormat = isIntraday ? TIME_FORMAT : DATE_FORMAT;
  const verticalBar = (relativeX: number) => Math.min(bars.length - 1, Math.max(0, Math.floor((relativeX - pad) / step)));

  function placeDrawing(relativeX: number, relativeY: number) {
    if (!tool || mode === "volume" || relativeX > endX || relativeY < pad || relativeY > H - pad) return;
    const point = {
      time: times[verticalBar(relativeX)],
      price: hi - (relativeY - pad) * (hi - lo) / (H - 2 * pad),
    };
    if (!anchor) setAnchor(point);
    else {
      setDrawings(current => [...current.slice(-19), { kind: tool, start: anchor, end: point }]);
      setAnchor(undefined);
      setTool(undefined);
    }
  }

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
        <label>Fiyat göstergesi <select value={overlay} disabled={!showOverlay}
          onChange={event => setOverlay(event.target.value as keyof typeof OVERLAYS)}>
          {Object.entries(OVERLAYS).map(([key, [label]]) => <option key={key} value={key}>{label}</option>)}
        </select></label>
        <label>Alt gösterge <select value={indicator}
          onChange={event => setIndicator(event.target.value as keyof typeof INDICATORS)}>
          {Object.entries(INDICATORS).map(([key, [label]]) => <option key={key} value={key}>{label}</option>)}
        </select></label>
        <button type="button" className="secondary-button" onClick={() => resize(-20)} disabled={windowSize <= 10} aria-label="Yakınlaştır">+</button>
        <button type="button" className="secondary-button" onClick={() => resize(20)} disabled={windowSize >= history.length} aria-label="Uzaklaştır">−</button>
        <button type="button" className="secondary-button" onClick={() => setExpanded(value => !value)}>{expanded ? "Grafiği küçült" : "Grafiği genişlet"}</button>
        <button type="button" className="secondary-button" disabled={mode === "volume"} aria-pressed={tool === "trend"}
          onClick={() => { setTool(tool === "trend" ? undefined : "trend"); setAnchor(undefined); }}>Trend çizgisi</button>
        <button type="button" className="secondary-button" disabled={mode === "volume"} aria-pressed={tool === "range"}
          onClick={() => { setTool(tool === "range" ? undefined : "range"); setAnchor(undefined); }}>Fiyat bölgesi</button>
        {drawings.length > 0 && <button type="button" className="secondary-button" onClick={() => setDrawings([])}>Çizimleri temizle</button>}

      </div>
      {windowSize < history.length && <label>Mum aralığı
        <input type="range" min={0} max={history.length - windowSize} value={history.length - windowSize - offset}
          onChange={event => { setOffset(history.length - windowSize - Number(event.target.value)); setActive(null); }} />
      </label>}
      {tool && <p className="hint" role="status">{anchor ? "İkinci noktayı seçin." : "Grafikte ilk noktayı seçin."}</p>}
      <div className="chart-ohlc hint">{quote.t} · A {quote.o} · Y {quote.h} · D {quote.l} · K {quote.c} · Hacim {quote.v}</div>
      <svg ref={plot} className={`price-plot${tool ? " drawing" : ""}`} viewBox={`0 0 ${W} ${size.height}`}
        role="img" aria-label={title} preserveAspectRatio="none"
        onClick={event => {
          const bounds = event.currentTarget.getBoundingClientRect();
          placeDrawing((event.clientX - bounds.left) / bounds.width * W,
            (event.clientY - bounds.top) / bounds.height * size.height);
        }}
        onPointerMove={event => {
          const bounds = event.currentTarget.getBoundingClientRect();
          const relativeX = (event.clientX - bounds.left) / bounds.width * W;
          setActive(relativeX <= endX ? verticalBar(relativeX) : null);
        }} onPointerLeave={() => setActive(null)}>
        <rect className="chart-surface" x={0} y={0} width={W} height={size.height} />
        {mode !== "volume" && ticks.map(tick => <g key={tick}>
          <line className="chart-grid" x1={pad} x2={endX} y1={y(tick)} y2={y(tick)} />
          <text className="chart-axis" x={W - 8} textAnchor="end" y={y(tick) + 4}>{PRICE_FORMAT.format(tick)}</text>
        </g>)}
        {dateTicks.map((index, stepIndex) => <g key={index}>
          <line className="chart-grid" x1={x(index)} x2={x(index)} y1={pad} y2={bottom} />
          <text className="chart-axis" x={x(index)} y={bottom + 17}
            textAnchor={stepIndex === 0 ? "start" : stepIndex === xSteps ? "end" : "middle"}>
            {dateFormat.format(new Date(times[index]))}
          </text>
        </g>)}
        <line className="chart-grid" x1={endX} x2={endX} y1={pad} y2={bottom} />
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
              <rect className="volume" x={x(i) - step * 0.35} width={Math.max(step * 0.7, 1)} y={bottom - (v[i] / vmax) * (mode === "volume" ? bottom - 4 : VH - 4)} height={(v[i] / vmax) * (mode === "volume" ? bottom - 4 : VH - 4)} />
            </g>
          );
        })}
        {overlays.map((values, i) => <polyline key={i} className={`sma ${i % 2 ? "slow" : "fast"}`} points={line(values)} />)}
        {mode !== "volume" && markers.map((m, index) => {
          const stamp = Date.parse(m.at);
          if (!Number.isFinite(stamp) || stamp < Date.parse(times[0]) || stamp > Date.parse(times.at(-1)!)) return null;
          const next = times.findIndex((t) => Date.parse(t) > stamp);
          const i = next < 0 ? times.length - 1 : next - 1;
          if (i < 0) return null;
          return <circle key={`${m.side}-${m.at}-${index}`} className={`marker ${m.side}`} cx={x(i)} cy={y(m.price)} r={4} />;
        })}
        {mode !== "volume" && drawings.map((item, index) => {
          const a = times.indexOf(item.start.time);
          const b = times.indexOf(item.end.time);
          if (a < 0 || b < 0) return null;
          const ax = x(a), bx = x(b);
          const ay = Math.max(pad, Math.min(H - pad, y(item.start.price)));
          const by = Math.max(pad, Math.min(H - pad, y(item.end.price)));
          return item.kind === "trend"
            ? <line className="chart-annotation" key={index} x1={ax} y1={ay} x2={bx} y2={by} />
            : <rect className="chart-region" key={index} x={Math.min(ax, bx)} y={Math.min(ay, by)}
                width={Math.abs(ax - bx)} height={Math.abs(ay - by)} />;
        })}
        {activeIndex !== null && <>
          <line x1={x(activeIndex)} x2={x(activeIndex)} y1="0" y2={bottom} stroke="var(--muted)" strokeDasharray="4 4" />
          {mode !== "volume" && <line x1="0" x2={endX} y1={y(c[activeIndex])} y2={y(c[activeIndex])} stroke="var(--muted)" strokeDasharray="4 4" />}
        </>}
      </svg>
      {indicator !== "none" && (
        indicatorValues.length > 0
          ? <svg className="indicator-chart" viewBox={`0 0 ${W} 80`} role="img" aria-label={INDICATORS[indicator][0]}>
              {indicatorSeries.map((values, i) => <polyline key={i} className={`sma ${i % 2 ? "slow" : "fast"}`} points={line(values, indicatorY)} />)}
            </svg>
          : <p className="hint">Bu gösterge için daha fazla mum gerekiyor.</p>
      )}
      <figcaption className="hint">
        {title} · {showOverlay && overlay !== "none" ? `${OVERLAYS[overlay][0]} · ` : ""}Geçmiş veri · Tarih ekseni UTC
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
