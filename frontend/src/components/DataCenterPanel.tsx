import { useState, type FormEvent } from "react";
import { api } from "../api/client";
import type { DataQuality } from "../api/types";
import { useApi } from "../api/useApi";
import { Badge } from "./Badge";

const MARKETS = ["binance_futures", "bealod_solana", "bist", "nasdaq", "nyse", "xetra"];
const TIMEFRAMES = ["1m", "5m", "15m", "1h", "4h", "1d"];

export function DataCenterPanel() {
  const { data: sources, error: sourceError, reload } = useApi(api.dataSources, 60000);
  const coverage = useApi(api.history);
  const [market, setMarket] = useState("nasdaq");
  const [adapter, setAdapter] = useState("");
  const [symbol, setSymbol] = useState("");
  const [timeframe, setTimeframe] = useState("1d");
  const [report, setReport] = useState<DataQuality | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const localSources = (sources ?? []).filter((s) => s.markets.includes(market) && !s.requires_network);
  const selected = localSources.some((s) => s.id === adapter) ? adapter : (localSources[0]?.id ?? "");

  function resetReport() {
    setReport(null);
    setError(null);
  }

  async function check(event: FormEvent) {
    event.preventDefault();
    if (busy || !selected) return;
    setBusy(true);
    resetReport();
    try {
      const result = await api.checkQuality({
        market_id: market, adapter_id: selected, symbol: symbol.trim(), timeframe,
      });
      setReport(result);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Veri kontrolü başarısız.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section>
      <div className="card">
        <h3>Veri kaynakları</h3>
        <p className="hint">Geçmiş veri durumu, canlı işlem izni değildir.</p>
        <button type="button" onClick={reload}>Kaynakları yenile</button>
        {sourceError && <p className="error">{sourceError}</p>}
        {!sources && !sourceError && <p>Yükleniyor…</p>}
        {sources && (
          <div className="scroll">
            <table>
              <thead><tr><th>Kaynak</th><th>Piyasa</th><th>Durum</th></tr></thead>
              <tbody>
                {sources.map((s) => (
                  <tr key={s.id}>
                    <td>{s.id}</td><td>{s.markets.join(", ") || "Araştırma"}</td>
                    <td><Badge value={s.state} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
      <article className="card">
        <h3>V131 arşiv kapsamı</h3>
        {coverage.error && <p role="alert" className="error">{coverage.error}</p>}
        {coverage.loading && <p role="status">Yükleniyor…</p>}
        {coverage.data && !coverage.data.markets && <p>UNAVAILABLE · {coverage.data.catalog?.state ?? "Katalog yok"}</p>}
        {coverage.data?.markets && <div className="scroll"><table>
          <thead><tr><th>Piyasa</th><th>Venue</th><th>Enstrüman</th><th>Mum</th><th>İlk UTC</th><th>Son UTC</th></tr></thead>
          <tbody>{coverage.data.markets.map(row => <tr key={`${row.market}/${row.venue}`}>
            <td>{row.market}</td><td>{row.venue}</td><td>{row.instruments}</td><td>{row.bars}</td>
            <td>{row.first_opened == null ? "—" : new Date(row.first_opened * 1000).toISOString().slice(0, 10)}</td>
            <td>{row.last_opened == null ? "—" : new Date(row.last_opened * 1000).toISOString().slice(0, 10)}</td>
          </tr>)}</tbody>
        </table></div>}
      </article>
      <form className="card form" onSubmit={check}>
        <h3>Mum kalitesi</h3>
        <label>Piyasa
          <select value={market} disabled={busy} onChange={(e) => {
            setMarket(e.target.value); setAdapter(""); resetReport();
          }}>
            {MARKETS.map((m) => <option key={m}>{m}</option>)}
          </select>
        </label>
        <label>Veri adaptörü
          <select value={selected} disabled={busy} onChange={(e) => {
            setAdapter(e.target.value); resetReport();
          }}>
            {!localSources.length && <option value="">Kaynak yok</option>}
            {localSources.map((s) => <option key={s.id} value={s.id}>{s.id}</option>)}
          </select>
        </label>
        <label>Enstrüman kimliği
          <input required maxLength={200} value={symbol} disabled={busy} onChange={(e) => {
            setSymbol(e.target.value); resetReport();
          }} />
        </label>
        <label>Zaman dilimi
          <select value={timeframe} disabled={busy} onChange={(e) => {
            setTimeframe(e.target.value); resetReport();
          }}>
            {TIMEFRAMES.map((tf) => <option key={tf}>{tf}</option>)}
          </select>
        </label>
        <button type="submit" disabled={busy || !selected}>{busy ? "Kontrol ediliyor…" : "Veriyi kontrol et"}</button>
        {error && <p role="alert" className="error">{error}</p>}
      </form>
      {report && (
        <div className="card" aria-live="polite">
          <h3>Kalite raporu: {report.symbol}</h3>
          <p><strong>{{
            rejected: "Reddedildi",
            gap_review_required: "Boşluk incelemesi gerekiyor",
            structural_checks_passed: "Yapısal kontroller geçti",
          }[report.status]}</strong></p>
          <p className="hint">Son {report.sample_limit} muma kadar örneklem; tam veri veya işlem onayı değildir.</p>
          <dl>
            <dt>İncelenen mum</dt><dd>{report.quality.rows}</dd>
            <dt>İlk UTC açılış</dt><dd>{report.quality.first_open ?? "Yok"}</dd>
            <dt>Son UTC açılış</dt><dd>{report.quality.last_open ?? "Yok"}</dd>
            <dt>Geçersiz mum</dt><dd>{report.quality.invalid_rows}</dd>
            <dt>Tekrar</dt><dd>{report.quality.duplicate_rows}</dd>
            <dt>Sıra hatası</dt><dd>{report.quality.out_of_order_rows}</dd>
            <dt>Kapanmamış mum</dt><dd>{report.quality.unclosed_rows}</dd>
            <dt>Olası eksik mum</dt><dd>{report.quality.candidate_missing_bars}</dd>
            <dt>Düzensiz aralık</dt><dd>{report.quality.irregular_intervals}</dd>
            <dt>Boşluk kontrol kapsamı</dt><dd>{report.quality.gap_scope}</dd>
          </dl>
        </div>
      )}
    </section>
  );
}
