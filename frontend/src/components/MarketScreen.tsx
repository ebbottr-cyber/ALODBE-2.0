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

function executionLabel(mode: string | undefined) {
  return mode === "DELAYED_AUTO_PAPER" ? "Gecikmeli Paper" : "Canlı kotasyonlu Paper";
}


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
  const [controlBusy, setControlBusy] = useState(false);
  const [selectedAccount, setSelectedAccount] = useState("");
  const [activationNote, setActivationNote] = useState("");
  const [approved, setApproved] = useState(false);

  const mine = (accounts.data ?? []).filter((a) => a.market_id === marketId);
  const localSources = (sources.data ?? []).filter((s) => s.markets.includes(marketId) && !s.requires_network);
  const status = detail.data?.status;
  const trades = detail.data?.trades ?? [];
  const performance = detail.data?.academy.overall;
  const limits = risk.data?.limits?.[marketId];
  const lastReplay = (replays.data ?? []).find((r) => r.status === "completed");

  const effectiveAccount = Number(selectedAccount) || status?.account_id || mine[0]?.id;
  const blocker = detail.data?.blocker ??
    (status?.state === "BLOCKED" ? status.reason : null);
  const reactivation = blocker === "execution_mode_reactivation_required";
  const needsActivation = !status?.enabled || reactivation;

  async function control(action: "start" | "stop") {
    setControlBusy(true);
    setMessage(null);
    try {
      if (action === "stop") {
        await api.stopAuto(marketId);
        setApproved(false);
      } else {
        if (needsActivation && effectiveAccount) {
          const prefix = status?.execution_mode === "DELAYED_AUTO_PAPER" ? "DELAYED AUTO PAPER" : "AUTO PAPER";
          await api.activateAuto(marketId, {
            account_id: effectiveAccount,
            confirmation: `${prefix} ${marketId} ${effectiveAccount}`,
            note: activationNote.trim(),
          });
          setApproved(false);
          setActivationNote("");
        }
        await api.startAuto(marketId);
      }
    } catch (error) {
      const reason = error instanceof Error ? error.message.replace(/^activation_blocked:/, "") : "";
      setMessage(BLOCKER_LABELS[reason] ?? "Auto Paper işlemi tamamlanamadı.");
    } finally {
      setControlBusy(false);
      detail.reload();
    }
  }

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
          { at: t.entry_observed_at ?? t.opened_at, side: "entry" as const, price: Number(t.entry_price) },
          ...(t.closed_at && t.exit_price ? [{ at: t.exit_observed_at ?? t.closed_at, side: "exit" as const, price: Number(t.exit_price) }] : []),
        ])
    : [];

  return (
    <section className="market-screen" aria-label={`${MARKET_TITLES[marketId]} ekranı`}>
      <div className="terminal-heading">
        <div>
          <p className="eyebrow">Paper terminali · Gerçek emir kapalı</p>
          <h2>{MARKET_TITLES[marketId]}</h2>
        </div>
      </div>
      {message && <p role="alert" className="error">{message}</p>}
      <div className="grid">
        <article className="card">
          <h3>Motor ve strateji</h3>
          {detail.error && <p className="error">{detail.error}</p>}
          {status ? (
            <dl className="kv">
              <dt>Durum</dt><dd><Badge value={AUTO_STATE_LABELS[status.state] ?? status.state} /></dd>
              <dt>Engel</dt><dd>{blocker ? BLOCKER_LABELS[blocker] ?? "Motor koşulları karşılanmadı" : "—"}</dd>
              <dt>İşlem modu</dt><dd>{executionLabel(status.execution_mode)}</dd>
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
              ? status?.execution_mode === "DELAYED_AUTO_PAPER"
                ? "İzinli 5 dakikalık kapanış gözlemi. Dolumda 10 baz puan kayma ve hesabın komisyonu uygulanır."
                : "Canlı kotasyonlu Paper, izinli ve zaman damgalı alış ve satış akışı kullanır."
              : "Kaynak onayı ve tazelik durumu Veri Kaynakları sayfasındadır."}
          </p>
          <ul>{localSources.map((s) => <li key={s.id}>{s.id} — <Badge value={s.state} /></li>)}</ul>
        </article>
      </div>

      <article className="card">
        <h3>Auto Paper denetimi</h3>
        {needsActivation && mine.length > 0 && <div className="form-row">
          <label>Paper hesabı
            <select value={effectiveAccount ?? ""} onChange={(event) => {
              setSelectedAccount(event.target.value);
              setApproved(false);
            }}>
              {mine.map(account => <option key={account.id} value={account.id}>{account.name} · {account.currency}</option>)}
            </select>
          </label>
          <label>Operatör notu
            <input value={activationNote} onChange={(event) => setActivationNote(event.target.value)} maxLength={500} />
          </label>
          <label><input type="checkbox" checked={approved} onChange={(event) => setApproved(event.target.checked)} /> Bu hesapta otomatik Paper işlemlerini onaylıyorum</label>
        </div>}
        {!effectiveAccount && <p className="hint">Bu piyasada kullanılabilir bir Paper hesabı bulunamadı.</p>}
        <div className="button-row">
          <button disabled={controlBusy || !status || Boolean(status.thread_alive) || !effectiveAccount ||
            Boolean(blocker && !reactivation) || (needsActivation && (!approved || !activationNote.trim()))}
            onClick={() => void control("start")}>Başlat</button>
          <button className="secondary-button" disabled={controlBusy || !status?.enabled}
            onClick={() => void control("stop")}>Durdur</button>
        </div>
      </article>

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
          <label>Zaman dilimi
            <select disabled={busy} value={timeframe} onChange={(e) => setTimeframe(e.target.value)}>
              {[...new Set(["5m", "1h", "1d", instrument?.timeframe ?? "1d"])].map(frame => <option key={frame} value={frame}>{frame}</option>)}
            </select>
          </label>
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
        <h3>Otomatik Paper işlemleri</h3>
        {performance && performance.trades > 0 && <dl className="kv">
          <dt>İşlem modu</dt><dd>{executionLabel(status?.execution_mode)}</dd>
          <dt>Kapanan işlem</dt><dd>{performance.trades}</dd>
          <dt>Net K/Z</dt><dd>{fmt(performance.net_pnl)} {mine[0]?.currency}</dd>
          <dt>Kazanma oranı</dt><dd>{performance.win_rate == null ? "—" : `%${fmt(String(performance.win_rate * 100))}`}</dd>
          <dt>Kâr faktörü</dt><dd>{fmt(performance.profit_factor?.toString())}</dd>
          <dt>Azami düşüş</dt><dd>{fmt(performance.max_drawdown)} {mine[0]?.currency}</dd>
        </dl>}
        {trades.length === 0 ? <p className="hint">Henüz otomatik paper işlemi yok.</p> : (
          <div className="scroll"><table>
            <thead><tr><th>Sembol</th><th>İşlem modu</th><th>Yön</th><th>Giriş</th><th>Çıkış</th><th>Neden</th><th>Net K/Z</th></tr></thead>
            <tbody>
              {trades.slice(0, 20).map((t) => (
                <tr key={t.id}><td>{t.symbol}</td><td>{executionLabel(t.execution_mode)}</td><td>{t.direction}</td><td>{fmt(t.entry_price)}</td><td>{fmt(t.exit_price)}</td><td>{t.exit_reason ?? "açık"}</td><td>{fmt(t.net_pnl)}</td></tr>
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
