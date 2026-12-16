import { useState } from "react";
import { api } from "../api/client";
import { useApi } from "../api/useApi";
import type { ChartData, InstrumentSelection, PaperPosition } from "../api/types";
import { MarketObservations } from "./MarketObservations";
import { Badge } from "./Badge";
import { PriceChart, EquityChart, type TradeMarker } from "./PriceChart";
import { AUTO_STATE_LABELS, BLOCKER_LABELS } from "./TerminalHome";

export const MARKET_TITLES: Record<string, string> = {
  bealod_solana: "BEALOD Solana",
  binance_futures: "Binance Futures",
  bist: "BIST",
  nasdaq: "NASDAQ",
  nyse: "NYSE",
  xetra: "XETRA",
};

const EQUITIES = ["bist", "nasdaq", "nyse", "xetra"];

function fmt(value: string | null | undefined) {
  if (value === null || value === undefined || value === "") return "—";
  const n = Number(value);
  return Number.isFinite(n) ? new Intl.NumberFormat("tr-TR", { maximumFractionDigits: 6 }).format(n) : value;
}

/** One market: its own account(s), worker, positions, history chart, risk and source state. */
export function MarketScreen({ marketId, instrument }: {
  marketId: string;
  instrument?: InstrumentSelection;
}) {
  const detail = useApi(() => api.autoWorker(marketId), 15000);
  const accounts = useApi(api.accounts, 30000);
  const risk = useApi(api.risk, 30000);
  const sources = useApi(api.dataSources);
  const replays = useApi(() => api.replays(marketId));
  const [positions, setPositions] = useState<Record<number, PaperPosition[]>>({});
  const [chart, setChart] = useState<ChartData | null>(null);
  const [chartError, setChartError] = useState<string | null>(null);
  const [symbol, setSymbol] = useState(instrument?.symbol ?? "");
  const [adapter, setAdapter] = useState(instrument?.adapter_id ?? "");
  const [timeframe, setTimeframe] = useState(instrument?.timeframe ?? "1d");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  const mine = (accounts.data ?? []).filter((a) => a.market_id === marketId);
  const localSources = (sources.data ?? []).filter((s) => s.markets.includes(marketId) && !s.requires_network);
  const status = detail.data?.status;
  const trades = detail.data?.trades ?? [];
  const limits = risk.data?.limits?.[marketId];
  const lastReplay = (replays.data ?? []).find((r) => r.status === "completed");

  async function loadPositions(accountId: number) {
    try {
      const rows = await api.positions(accountId);
      setPositions((p) => ({ ...p, [accountId]: rows }));
    } catch (e) {
      setMessage(e instanceof Error ? e.message : String(e));
    }
  }

  async function loadChart() {
    setChart(null);
    setChartError(null);
    setBusy(true);
    try {
      setChart(await api.chart({ market_id: marketId, adapter_id: adapter || localSources[0]?.id || "", symbol: symbol.trim(), timeframe }));
    } catch (e) {
      setChart(null);
      setChartError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  const markers: TradeMarker[] = chart
    ? trades
        .filter((t) => t.symbol === chart.symbol)
        .flatMap((t) => [
          { at: t.opened_at, side: "entry" as const, price: Number(t.entry_price) },
          ...(t.closed_at && t.exit_price ? [{ at: t.closed_at, side: "exit" as const, price: Number(t.exit_price) }] : []),
        ])
    : [];

  return (
    <section className="market-screen" aria-label={`${MARKET_TITLES[marketId]} ekranı`}>
      <div className="terminal-heading">
        <div>
          <p className="eyebrow">LIVE PAPER · gerçek emir kapalı</p>
          <h2>{MARKET_TITLES[marketId]}</h2>
        </div>
        <span className="badge muted">Auto Paper · Salt okunur</span>
      </div>
      {message && <p role="alert" className="error">{message}</p>}
      <div className="grid">
        <article className="card">
          <h3>Motor ve strateji</h3>
          {detail.error && <p className="error">{detail.error}</p>}
          {status ? (
            <dl className="kv">
              <dt>Durum</dt><dd><Badge value={AUTO_STATE_LABELS[status.state] ?? status.state} /></dd>
              <dt>Engel</dt><dd>{detail.data?.blocker ? BLOCKER_LABELS[detail.data.blocker] ?? detail.data.blocker : "—"}</dd>
              <dt>Strateji</dt><dd>{status.strategy}</dd>
              <dt>Model</dt><dd>{typeof status.ai_model === "string" ? status.ai_model : JSON.stringify(status.ai_model ?? "—")}</dd>
              <dt>Son fiyat</dt><dd>{status.last_price_at ? new Date(status.last_price_at).toLocaleString("tr-TR") : "—"}</dd>
              <dt>Son sinyal</dt><dd>{status.last_signal ?? "—"}</dd>
              <dt>Gerçek emir</dt><dd>Kapalı</dd>
            </dl>
          ) : <p>Yükleniyor…</p>}
        </article>
        <article className="card">
          <h3>Risk durumu</h3>
          {limits ? (
            <dl className="kv">
              <dt>İşlem</dt><dd>{limits.trading_enabled ? "Açık" : "Kapalı"}</dd>
              <dt>Kill switch</dt><dd>{risk.data?.kill_switch_active ? "AKTİF" : "Pasif"}</dd>
              <dt>Maks. emir</dt><dd>{fmt(limits.max_order_notional)}</dd>
              <dt>Günlük zarar</dt><dd>{fmt(limits.max_daily_loss)}</dd>
              <dt>Maks. düşüş %</dt><dd>{fmt(limits.max_drawdown_pct)}</dd>
            </dl>
          ) : <p className="hint">Risk sınırı okunamadı.</p>}
        </article>
        <article className="card">
          <h3>Veri kaynağı</h3>
          <p className="hint">
            {EQUITIES.includes(marketId)
              ? "Canlı paper yalnızca izinli, zaman damgalı bid/ask akışıyla çalışır; yoksa BLOCKED. Geçmiş veri yalnız grafik ve replay içindir."
              : "Kaynak onayı ve tazelik durumu Veri Kaynakları sayfasındadır."}
          </p>
          <ul>{localSources.map((s) => <li key={s.id}>{s.id} — <Badge value={s.state} /></li>)}</ul>
        </article>
      </div>

      <article className="card">
        <h3>Hesaplar ve pozisyonlar</h3>
        {mine.length === 0 && <p className="hint">Bu piyasa için paper hesabı yok.</p>}
        {mine.map((a) => (
          <div key={a.id}>
            <p>
              <strong>{a.name}</strong> · Özsermaye {fmt(a.equity)} {a.currency} · Nakit {fmt(a.cash)} {a.currency} · Açık {a.open_positions}{" "}
              <button className="secondary-button" onClick={() => loadPositions(a.id)}>Pozisyonları göster</button>
            </p>
            {positions[a.id] && (
              <div className="scroll"><table>
                <thead><tr><th>Sembol</th><th>Miktar</th><th>Ort. fiyat</th><th>Son işaret</th></tr></thead>
                <tbody>
                  {positions[a.id].filter((p) => Number(p.quantity) !== 0).map((p) => (
                    <tr key={p.symbol}><td>{p.symbol}</td><td>{fmt(p.quantity)}</td><td>{fmt(p.avg_price)}</td><td>{fmt(p.last_price)}</td></tr>
                  ))}
                </tbody>
              </table></div>
            )}
          </div>
        ))}
      </article>

      <article className="card">
        <h3>Grafik (geçmiş veri)</h3>
        <div className="form-row">
          <label>Kaynak
            <select disabled={busy} value={adapter} onChange={(e) => setAdapter(e.target.value)}>
              <option value="">{localSources[0]?.id ?? "kaynak yok"}</option>
              {localSources.map((s) => <option key={s.id} value={s.id}>{s.id}</option>)}
            </select>
          </label>
          <label>Sembol <input disabled={busy} value={symbol} onChange={(e) => setSymbol(e.target.value)} maxLength={200} /></label>
          {instrument && <label>Zaman dilimi
            <select disabled={busy} value={timeframe} onChange={(e) => setTimeframe(e.target.value)}>
              <option value={instrument.timeframe}>{instrument.timeframe}</option>
            </select>
          </label>}
          <button disabled={busy || !symbol.trim() || localSources.length === 0} onClick={loadChart}>
            {busy ? "Yükleniyor…" : "Grafiği yükle"}
          </button>
        </div>
        {chartError && <p className="error">{chartError}</p>}
        {chart && <>
          <p className="hint">
            {chart.data_status ?? chart.price_kind} · {chart.adapter_id} · {chart.currency ?? "—"} ·
            {" "}{chart.timeframe} · Son mum {chart.last_bar_at ?? chart.bars.at(-1)?.t ?? "—"} ·
            {" "}Mum yaşı {chart.bar_age_seconds == null ? "—" : `${chart.bar_age_seconds} sn`}
          </p>
          <PriceChart key={JSON.stringify([chart.adapter_id, chart.symbol, chart.timeframe])} bars={chart.bars} markers={markers} title={`${chart.symbol} ${chart.timeframe}`} />
        </>}
      </article>

      <article className="card">
        <h3>İşlem geçmişi (LIVE PAPER)</h3>
        {trades.length === 0 ? <p className="hint">Henüz otomatik paper işlemi yok.</p> : (
          <div className="scroll"><table>
            <thead><tr><th>Sembol</th><th>Yön</th><th>Giriş</th><th>Çıkış</th><th>Neden</th><th>Net K/Z</th></tr></thead>
            <tbody>
              {trades.slice(0, 20).map((t) => (
                <tr key={t.id}><td>{t.symbol}</td><td>{t.direction}</td><td>{fmt(t.entry_price)}</td><td>{fmt(t.exit_price)}</td><td>{t.exit_reason ?? "açık"}</td><td>{fmt(t.net_pnl)}</td></tr>
              ))}
            </tbody>
          </table></div>
        )}
      </article>

      {(marketId === "bealod_solana" || marketId === "binance_futures") && <MarketObservations marketId={marketId} />}
      {EQUITIES.includes(marketId) && (
        <article className="card">
          <h3>Son REPLAY özsermaye eğrisi</h3>
          <p className="hint">REPLAY sonuçları araştırmadır; canlı performans sayılmaz.</p>
          {lastReplay ? <ReplayEquity id={lastReplay.id} /> : <p className="hint">Bu piyasa için replay çalıştırılmadı.</p>}
        </article>
      )}
    </section>
  );
}

function ReplayEquity({ id }: { id: number }) {
  const { data } = useApi(() => api.replay(id));
  if (!data?.report) return <p>Replay raporu mevcut değil.</p>;
  return <EquityChart points={data.report.equity_curve} title={`Replay #${id} · ${data.symbol} · ${data.currency}`} />;
}
