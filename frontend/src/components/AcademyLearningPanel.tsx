import { useState, type FormEvent } from "react";
import { api } from "../api/client";
import type { LearningSide, OptimizationMetrics, OptimizationRun } from "../api/types";
import { useApi } from "../api/useApi";
import { Badge } from "./Badge";

const MARKETS = ["bist", "nasdaq", "nyse", "xetra", "binance_futures", "bealod_solana"];

function pct(v: number | null | undefined) {
  return v === null || v === undefined ? "—" : `${(v * 100).toFixed(2)}%`;
}

function Side({ title, side }: { title: string; side: LearningSide }) {
  return (
    <div>
      <h4>{title}: {side.trades}</h4>
      <dl>
        <dt>Ort. getiri</dt><dd>{side.avg_return_pct ?? "—"}%</dd>
        <dt>Ort. MFE / MAE</dt><dd>{side.avg_mfe_pct ?? "—"}% / {side.avg_mae_pct ?? "—"}%</dd>
        <dt>Ort. süre</dt><dd>{side.avg_holding_seconds === null ? "—" : `${Math.round(side.avg_holding_seconds / 60)} dk`}</dd>
      </dl>
    </div>
  );
}

function Metrics({ label, m }: { label: string; m?: OptimizationMetrics }) {
  if (!m) return null;
  return (
    <tr>
      <td>{label}</td><td>{m.trades}</td><td>{pct(m.net_return)}</td>
      <td>{m.sharpe ?? "—"}</td><td>{pct(m.max_drawdown)}</td><td>{m.profit_factor ?? "—"}</td>
    </tr>
  );
}

function Run({ run }: { run: OptimizationRun }) {
  const ft = run.report?.final_test;
  return (
    <article className="card" data-testid={`optimization-${run.id}`}>
      <h4>#{run.id} {run.market_id} · {run.symbol} · {run.timeframe} <Badge value={run.decision ?? run.status} /></h4>
      <p className="hint">İlerleme: {run.progress.length}/{run.families.length} strateji ailesi{run.error ? ` · Hata: ${run.error}` : ""}</p>
      {run.report?.selected_family && (
        <p>Seçilen: {run.report.selected_family} {JSON.stringify(run.report.selected_params)}</p>
      )}
      {ft && (
        <div className="scroll"><table>
          <thead><tr><th>Son test</th><th>İşlem</th><th>Net</th><th>Sharpe</th><th>Maks. DD</th><th>PF</th></tr></thead>
          <tbody>
            <Metrics label="Aday" m={ft.candidate} />
            <Metrics label="Mevcut (baseline)" m={ft.baseline} />
            <Metrics label="2× maliyet" m={ft.cost_stress} />
          </tbody>
        </table></div>
      )}
      {run.report?.reasons && run.report.reasons.length > 0 && <p className="hint">Red nedenleri: {run.report.reasons.join(", ")}</p>}
    </article>
  );
}

export function AcademyLearningPanel() {
  const learning = useApi(api.learning, 30000);
  const requests = useApi(api.learningRequests, 30000);
  const runs = useApi(api.optimizations, 5000);
  const sources = useApi(api.dataSources, 60000);
  const [market, setMarket] = useState("bist");
  const [adapter, setAdapter] = useState("");
  const [symbol, setSymbol] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const local = (sources.data ?? []).filter((s) => s.markets.includes(market) && !s.requires_network && s.state === "ready");
  const selectedAdapter = local.some((s) => s.id === adapter) ? adapter : (local[0]?.id ?? "");
  const running = (runs.data ?? []).some((r) => r.status === "running");

  async function start(event: FormEvent) {
    event.preventDefault();
    if (busy || !selectedAdapter || !symbol.trim()) return;
    setBusy(true);
    setMessage(null);
    try {
      const run = await api.startOptimization({ market_id: market, adapter_id: selectedAdapter, symbol: symbol.trim(), timeframe: "1d" });
      setMessage(`Optimizasyon #${run.id} başladı. Sonuç yalnızca rapordur; aktif strateji değişmez.`);
      runs.reload();
    } catch (e) {
      setMessage(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function refresh() {
    await api.refreshLearningRequests();
    requests.reload();
  }

  const report = learning.data;
  return (
    <section data-testid="academy-learning">
      <h3>Sürekli öğrenme (paper işlem sonuçları)</h3>
      {learning.error && <p className="error">{learning.error}</p>}
      {report && (
        <>
          <p className="hint">
            {report.closed_trades} kapanmış gerçek paper işlem (fixture hariç). Karar için strateji/model başına en az 30 işlem gerekir.
            Çevrimiçi öğrenme: <Badge value={report.online_learning.status} /> ({report.online_learning.reason})
          </p>
          {report.closed_trades > 0 && (
            <div className="grid">
              <Side title="Kazançlı" side={report.winners} />
              <Side title="Zararlı" side={report.losers} />
            </div>
          )}
          <ul>
            {Object.entries({ ...report.strategies, ...report.models }).map(([k, v]) => (
              <li key={k}>{k}: <Badge value={v.status} /> ({v.trades} işlem{v.signal_score_psi != null ? ` · PSI ${v.signal_score_psi}` : ""})</li>
            ))}
          </ul>
        </>
      )}
      <h4>Yeniden eğitim / karantina talepleri (yalnızca öneri)</h4>
      <button className="secondary-button" onClick={refresh}>Kanıtları yeniden değerlendir</button>
      {(requests.data ?? []).length === 0 ? <p className="hint">Açık talep yok.</p> : (
        <ul>{(requests.data ?? []).map((r) => <li key={r.id}>#{r.id} {r.market_id} {r.subject_kind}:{r.subject} → {r.action} <Badge value={r.status} /></li>)}</ul>
      )}

      <h3>Strateji optimizasyonu (walk-forward, son test ayrı)</h3>
      <form onSubmit={start} className="form-row">
        <select value={market} onChange={(e) => setMarket(e.target.value)} aria-label="Piyasa">
          {MARKETS.map((m) => <option key={m} value={m}>{m}</option>)}
        </select>
        <select value={selectedAdapter} onChange={(e) => setAdapter(e.target.value)} aria-label="Veri kaynağı">
          {local.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
        </select>
        <input value={symbol} onChange={(e) => setSymbol(e.target.value)} placeholder="Sembol" aria-label="Sembol" />
        <button type="submit" disabled={busy || running || !selectedAdapter}>Optimizasyonu başlat</button>
      </form>
      {!selectedAdapter && <p className="hint">Bu piyasa için hazır yerel tarihsel veri kaynağı yok.</p>}
      {message && <p className="hint">{message}</p>}
      {(runs.data ?? []).length === 0 ? <p className="hint">Henüz optimizasyon çalıştırılmadı.</p> : (runs.data ?? []).map((r) => <Run key={r.id} run={r} />)}
    </section>
  );
}
