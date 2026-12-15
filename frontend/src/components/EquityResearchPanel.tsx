import { useState, type FormEvent } from "react";
import { api } from "../api/client";
import type { EquityResearch } from "../api/types";
import { useApi } from "../api/useApi";

const MARKETS = [
  { id: "bist", name: "BIST", currency: "TRY" },
  { id: "nasdaq", name: "NASDAQ", currency: "USD" },
  { id: "nyse", name: "NYSE", currency: "USD" },
  { id: "xetra", name: "XETRA", currency: "EUR" },
];

function number(value: string) {
  const numeric = Number(value);
  return Number.isFinite(numeric)
    ? new Intl.NumberFormat("tr-TR", { maximumFractionDigits: 4 }).format(numeric)
    : value;
}

export function EquityResearchPanel() {
  const { data: sources, error: sourceError } = useApi(api.dataSources, 60000);
  const { data: integrations } = useApi(api.integrations, 60000);
  const [simulationEngine, setSimulationEngine] = useState("native");
  const externalReady = (id: string) => Boolean(integrations?.some((i) => i.id === id && i.status === "ready" && i.capabilities.includes("backtest")));
  const [market, setMarket] = useState("bist");
  const [adapter, setAdapter] = useState("");
  const [symbol, setSymbol] = useState("");
  const [capital, setCapital] = useState("");
  const [budget, setBudget] = useState("");
  const [fee, setFee] = useState("");
  const [slippage, setSlippage] = useState("");
  const [report, setReport] = useState<EquityResearch | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const local = (sources ?? []).filter((s) => s.markets.includes(market) && !s.requires_network);
  const selected = local.some((s) => s.id === adapter) ? adapter : (local[0]?.id ?? "");
  const currency = MARKETS.find((m) => m.id === market)?.currency ?? "";

  function clearReport() {
    setReport(null);
    setError(null);
  }

  async function run(event: FormEvent) {
    event.preventDefault();
    if (busy || !selected) return;
    clearReport();
    if (Number(budget) > Number(capital)) {
      setError("İşlem bütçesi araştırma sermayesini aşamaz.");
      return;
    }
    setBusy(true);
    try {
      setReport(await api.equityResearch(market, {
        adapter_id: selected,
        symbol: symbol.trim(),
        initial_cash: capital,
        entry_budget: budget,
        fee_bps: fee,
        slippage_bps: slippage,
        simulation_engine: simulationEngine,
      }));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Araştırma başarısız.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section>
      <form className="card form" onSubmit={run}>
        <h3>SMA 20/50 — geçmiş veri araştırması</h3>
        <p className="hint">Günlük kapanmış mumlar; yalnızca long veya nakit. Gerçek ve paper emirleri kapalıdır.</p>
        {sourceError && <p className="error">{sourceError}</p>}
        <label>Piyasa
          <select value={market} disabled={busy} onChange={(e) => {
            setMarket(e.target.value); setAdapter(""); setSymbol(""); setCapital(""); setBudget(""); clearReport();
          }}>
            {MARKETS.map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
          </select>
        </label>
        <label>Geçmiş veri kaynağı
          <select value={selected} disabled={busy} onChange={(e) => { setAdapter(e.target.value); clearReport(); }}>
            {!local.length && <option value="">Kaynak yok</option>}
            {local.map((s) => <option key={s.id} value={s.id}>{s.id} — {s.state}</option>)}
          </select>
        </label>
        <label>Simülasyon motoru
          <select value={simulationEngine} disabled={busy} onChange={(e) => { setSimulationEngine(e.target.value); clearReport(); }}>
            <option value="native">ALODBE referans motoru</option>
            <option value="vectorbt" disabled={!externalReady("vectorbt")}>VectorBT — karşılaştırma</option>
            <option value="nautilus" disabled={!externalReady("nautilus")}>NautilusTrader — olay simülasyonu</option>
          </select>
        </label>
        <label>Enstrüman kimliği
          <input required maxLength={200} value={symbol} disabled={busy} onChange={(e) => { setSymbol(e.target.value); clearReport(); }} />
        </label>
        <label>Araştırma sermayesi ({currency})
          <input type="number" min="0.01" max="1000000000" step="any" required value={capital} disabled={busy} onChange={(e) => { setCapital(e.target.value); clearReport(); }} />
        </label>
        <label>Azami işlem bütçesi ({currency})
          <input type="number" min="0.01" max="1000000000" step="any" required value={budget} disabled={busy} onChange={(e) => { setBudget(e.target.value); clearReport(); }} />
        </label>
        <label>Komisyon (baz puan)
          <input type="number" min="0" max="1000" step="any" required value={fee} disabled={busy} onChange={(e) => { setFee(e.target.value); clearReport(); }} />
        </label>
        <label>Fiyat kayması (baz puan)
          <input type="number" min="0" max="1000" step="any" required value={slippage} disabled={busy} onChange={(e) => { setSlippage(e.target.value); clearReport(); }} />
        </label>
        <p className="hint">100 baz puan = %1. Girilen maliyetler varsayımsal araştırma maliyetleridir.</p>
        <button type="submit" disabled={busy || !selected || (simulationEngine !== "native" && !externalReady(simulationEngine))}>{busy ? "Test ediliyor…" : "Geçmiş veri testini çalıştır"}</button>
        {error && <p role="alert" className="error">{error}</p>}
      </form>
      {report && (
        <article className="card" aria-live="polite">
          <h3>{report.market_id.toUpperCase()} · {report.instrument_id}</h3>
          <p>{report.status === "RESEARCH_COMPLETE" ? "Geçmiş veri simülasyonu tamamlandı" : "Araştırma engellendi"} — {report.reason}</p>
          <p className="hint">İncelenen mum: {report.quality.rows}. Örneklem sınırı: {report.sample_limit}.</p>
          {report.metrics && (
            <>
              <dl>
                <dt>Son tarihsel sinyal</dt><dd>{report.latest_bias}</dd>
                <dt>Başlangıç sermayesi</dt><dd>{number(report.metrics.initial_cash)} {report.currency}</dd>
                <dt>Kapanış fiyatıyla değerleme</dt><dd>{number(report.metrics.ending_equity_close_mark)} {report.currency}</dd>
                <dt>Simülasyon kâr/zararı</dt><dd>{number(report.metrics.net_pnl_close_mark)} {report.currency}</dd>
                <dt>Simülasyon getirisi</dt><dd>%{number(report.metrics.return_pct)}</dd>
                <dt>Azami kapanış bazlı düşüş</dt><dd>%{number(report.metrics.max_drawdown_pct_close_marks)}</dd>
                <dt>Simülasyon komisyonu</dt><dd>{number(report.metrics.fees_paid)} {report.currency}</dd>
                <dt>Simüle edilen işlem sayısı</dt><dd>{report.metrics.simulated_trade_count}</dd>
              </dl>
              <div className="scroll">
                <table>
                  <thead><tr><th>Tarih (UTC)</th><th>Yön</th><th>Adet</th><th>Varsayımsal fiyat</th></tr></thead>
                  <tbody>
                    {report.recent_simulated_trades.map((t) => (
                      <tr key={t.simulated_open_utc + t.side}>
                        <td>{t.simulated_open_utc}</td><td>{t.side}</td><td>{number(t.quantity)}</td><td>{number(t.simulated_price)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
          {report.external_replay && (
            <div>
              <h3>{report.external_replay.engine} · {report.external_replay.library_version}</h3>
              <dl>
                <dt>Emir planıyla uyum</dt><dd>{report.external_replay.reconciliation === "MATCH" ? "Uyumlu" : "Fark var"}</dd>
                <dt>Planlanan emir</dt><dd>{report.external_replay.planned_orders}</dd>
                <dt>Simülasyon gerçekleşmesi</dt><dd>{report.external_replay.simulated_fills}</dd>
                <dt>Gerçekleşmelerden hesaplanan değer</dt><dd>{number(report.external_replay.ending_equity_from_fills)} {report.currency}</dd>
                <dt>Simüle edilen komisyon</dt><dd>{number(report.external_replay.fees_paid)} {report.currency}</dd>
                <dt>Fark sayısı</dt><dd>{report.external_replay.mismatch_count}</dd>
              </dl>
              {report.external_replay.mismatches.map((m, i) => <p key={i} className="error">{m}</p>)}
              <p className="hint">Aynı emir planının tekrar yürütülmesi; bağımsız strateji optimizasyonu değildir. Nautilus kotasyon ve derinlik varsayımları gerçek emir defteri verisi değildir.</p>
            </div>
          )}
          <p className="hint">Veri kapsamı, kurumsal işlemler, tatil takvimi ve likidite doğrulanmamıştır. Bu sonuç bir işlem onayı veya gerçekleşmiş performans değildir.</p>
        </article>
      )}
    </section>
  );
}
