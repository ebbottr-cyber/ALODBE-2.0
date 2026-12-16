import { useState, type FormEvent } from "react";
import { api } from "../api/client";
import { useApi } from "../api/useApi";
import type { ReplayRun } from "../api/types";
import { Badge } from "./Badge";
import { EquityChart } from "./PriceChart";

const MARKETS = ["bist", "nasdaq", "nyse", "xetra"];

/** Equity REPLAY research: separate simulation per market, never the live paper ledger. */
export function ReplayPanel() {
  const sources = useApi(api.dataSources);
  const runs = useApi(() => api.replays());
  const [market, setMarket] = useState("nasdaq");
  const [adapter, setAdapter] = useState("");
  const [symbol, setSymbol] = useState("");
  const [timeframe, setTimeframe] = useState("1d");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<ReplayRun | null>(null);
  const options = (sources.data ?? []).filter((s) => s.markets.includes(market) && !s.requires_network);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const run = await api.runReplay({
        market_id: market,
        adapter_id: adapter || options[0]?.id || "",
        symbol,
        timeframe,
        ...(start ? { start: `${start}T00:00:00+00:00` } : {}),
        ...(end ? { end: `${end}T23:59:59+00:00` } : {}),
      });
      setResult(run);
      runs.reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  const report = result?.report;
  return (
    <section>
      <p className="hint">
        REPLAY PAPER: SMA20/50, sinyal kapanışta, dolum sonraki barın açılışında. Merkezi risk sınırları, komisyon ve
        kayma uygulanır. Sonuçlar canlı paper defterinden tamamen ayrıdır ve canlı performans sayılmaz.
      </p>
      <form className="card form-row" onSubmit={submit}>
        <label>Piyasa
          <select value={market} onChange={(e) => { setMarket(e.target.value); setAdapter(""); }}>
            {MARKETS.map((m) => <option key={m} value={m}>{m.toUpperCase()}</option>)}
          </select>
        </label>
        <label>Veri kaynağı
          <select value={adapter} onChange={(e) => setAdapter(e.target.value)}>
            {options.map((s) => <option key={s.id} value={s.id}>{s.id}</option>)}
          </select>
        </label>
        <label>Sembol <input required value={symbol} maxLength={40} onChange={(e) => setSymbol(e.target.value.toUpperCase())} /></label>
        <label>Zaman dilimi
          <select value={timeframe} onChange={(e) => setTimeframe(e.target.value)}>
            <option value="1d">1d</option><option value="1h">1h</option><option value="5m">5m</option>
          </select>
        </label>
        <label>Başlangıç <input type="date" value={start} onChange={(e) => setStart(e.target.value)} /></label>
        <label>Bitiş <input type="date" value={end} onChange={(e) => setEnd(e.target.value)} /></label>
        <button disabled={busy || !symbol || options.length === 0}>Replay çalıştır</button>
      </form>
      {error && <p role="alert" className="error">{error}</p>}
      {result && (
        <article className="card">
          <h3>Replay #{result.id} · {result.market_id.toUpperCase()} {result.symbol} · {result.currency} <Badge value={result.status} /></h3>
          {result.error && <p className="error">{result.error}</p>}
          {report && (
            <>
              <dl className="kv">
                <dt>Net K/Z</dt><dd>{report.net_pnl} {result.currency}</dd>
                <dt>Kapanan işlem</dt><dd>{report.metrics.closed_trades}</dd>
                <dt>Kazanma oranı</dt><dd>{report.metrics.win_rate ?? "—"}</dd>
                <dt>Kâr faktörü</dt><dd>{report.metrics.profit_factor ?? "—"}</dd>
                <dt>Maks. düşüş %</dt><dd>{report.metrics.max_drawdown_pct}</dd>
                <dt>Sharpe / Sortino</dt><dd>{report.metrics.sharpe ?? "—"} / {report.metrics.sortino ?? "—"} {report.metrics.ratio_note === "insufficient_sample" ? "(örnek yetersiz)" : ""}</dd>
                <dt>Veri kalitesi</dt><dd>{report.data_quality.status} · boşluk {report.data_quality.gap_count} · olası kurumsal işlem {report.data_quality.corporate_action_count}</dd>
                <dt>Girdi özeti</dt><dd><code>{report.input_sha256.slice(0, 16)}…</code></dd>
              </dl>
              <EquityChart points={report.equity_curve} title="Replay özsermaye eğrisi" />
              <h4>Açık pozisyonlar ({report.open_positions.length}) · İşlemler ({report.trades.length})</h4>
              <table>
                <thead><tr><th>#</th><th>Giriş</th><th>Fiyat</th><th>Çıkış</th><th>Neden</th><th>Komisyon</th><th>Kayma</th><th>Net</th></tr></thead>
                <tbody>
                  {report.trades.slice(-50).map((t) => (
                    <tr key={t.seq}><td>{t.seq}</td><td>{t.entry_at.slice(0, 10)}</td><td>{Number(t.entry_price).toFixed(4)}</td><td>{t.exit_at?.slice(0, 10) ?? "açık"}</td><td>{t.exit_reason ?? "—"}</td><td>{Number(t.commission).toFixed(2)}</td><td>{Number(t.slippage).toFixed(2)}</td><td>{t.net_pnl ? Number(t.net_pnl).toFixed(2) : "—"}</td></tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
        </article>
      )}
      <article className="card">
        <h3>Son replay çalışmaları</h3>
        {(runs.data ?? []).length === 0 ? <p className="hint">Henüz replay yok.</p> : (
          <table>
            <thead><tr><th>#</th><th>Piyasa</th><th>Sembol</th><th>Durum</th><th>Getiri %</th><th>Maks. düşüş %</th><th>Veri</th></tr></thead>
            <tbody>
              {(runs.data ?? []).map((r) => (
                <tr key={r.id}><td>{r.id}</td><td>{r.market_id}</td><td>{r.symbol}</td><td>{r.status}</td><td>{r.metrics?.total_return_pct ?? "—"}</td><td>{r.metrics?.max_drawdown_pct ?? "—"}</td><td>{r.data_quality ?? "—"}</td></tr>
              ))}
            </tbody>
          </table>
        )}
      </article>
    </section>
  );
}
