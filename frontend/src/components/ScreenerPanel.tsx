import { useState, type FormEvent } from "react";
import { downloadCsv, textCell } from "../utils/csv";
import { api } from "../api/client";
import type { InstrumentSelection, TechnicalScan } from "../api/types";
import { MARKET_NAMES, type MarketId } from "./InstrumentBrowser";

const PRESETS = {
  all: "Tümü", trend: "SMA20 trendi", breakout: "20 mum zirve kırılımı",
  volume_spike: "Göreceli hacim ≥ 2", oversold: "RSI < 30",
};

function display(value: string | null, digits = 2) {
  return value == null ? "—" : new Intl.NumberFormat("tr-TR", { maximumFractionDigits: digits }).format(Number(value));
}

function exportScan(scan: TechnicalScan) {
  const header = "market,source,symbol,last_bar_at,return_pct,rsi14,relative_volume20,reasons";
  const rows = scan.items.map(row => [
    textCell(scan.market_id), textCell(scan.adapter_id ?? ""), textCell(row.symbol),
    textCell(row.last_bar_at), row.metrics.return_1_pct ?? "", row.metrics.rsi14_simple ?? "",
    row.metrics.relative_volume20 ?? "", textCell(row.reasons.join(", ")),
  ].join(","));
  downloadCsv("alodbe-historical-scan.csv", [header, ...rows]);
}

export function ScreenerPanel({ select }: { select: (instrument: InstrumentSelection) => void }) {
  const [market, setMarket] = useState<MarketId>("bist");
  const [profile, setProfile] = useState("all");
  const [prefix, setPrefix] = useState("");
  const [scan, setScan] = useState<TechnicalScan>();
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [ascending, setAscending] = useState(false);

  async function fetchPage(after = "") {
    if (busy) return;
    setBusy(true);
    setError(undefined);
    setScan(undefined);
    try {
      setScan(await api.technicalScan({ market_id: market, profile, q: prefix.trim(), after }));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    void fetchPage();
  }

  return <section className="card">
    <h2>Opportunity Radar</h2>
    <p className="hint">V131 kataloğundan sayfa başına 16 sembol, seri başına en fazla 65 kapanmış günlük mum. Sonuçlar tarihsel araştırma adaylarıdır. RSI, 14 mumluk basit ortalama ile hesaplanır.</p>
    <form className="form-row" onSubmit={submit}>
      <label>Piyasa <select value={market} disabled={busy} onChange={event => {
        setMarket(event.target.value as MarketId); setScan(undefined);
      }}>
        {Object.entries(MARKET_NAMES).map(([id, name]) => <option key={id} value={id}>{name}</option>)}</select></label>
      <label>İnceleme <select value={profile} disabled={busy} onChange={event => {
        setProfile(event.target.value); setScan(undefined);
      }}>
        {Object.entries(PRESETS).map(([id, name]) => <option key={id} value={id}>{name}</option>)}</select></label>
      <label>Sembol öneki <input value={prefix} maxLength={200} disabled={busy} onChange={event => {
        setPrefix(event.target.value); setScan(undefined);
      }} /></label>
      <button disabled={busy} type="submit">{busy ? "Taranıyor…" : "Sayfayı tara"}</button>
    </form>
    {error && <p role="alert" className="error">{error}</p>}
    {scan && <>
      <p className="hint">{scan.status} · {scan.adapter_id ?? "—"} · 1d · {scan.observed_at} ·
        {" "}{scan.source_universe_page_size} katalog satırı · {scan.unreadable_series} okunamayan seri</p>
      {scan.status === "UNAVAILABLE" && <p>Bu piyasanın V131 kataloğu kullanılamıyor.</p>}
      {scan.status === "HISTORICAL" && !scan.items.length && <p>Bu sayfada filtreyle eşleşen yeterli veri yok.</p>}
      {scan.items.length > 0 && <>
        <div className="scroll"><table>
          <thead><tr><th>Sembol</th><th>Son mum</th><th>Kapanış ({scan.currency})</th>
            <th aria-sort={ascending ? "ascending" : "descending"}><button className="secondary-button" type="button"
              onClick={() => setAscending(value => !value)}>1 mum %</button></th>
            <th>20 mum %</th><th>RSI 14</th><th>Hacim / 20</th><th>MFI</th><th>OBV</th><th>A/D</th>
            <th>Örneklem VWAP</th><th>Seçilme nedeni</th></tr></thead>
          <tbody>{(ascending ? [...scan.items].reverse() : scan.items).map(row => (
            <tr key={row.symbol}><td><button type="button" className="secondary-button"
              onClick={() => scan.adapter_id && select({
                market_id: scan.market_id, adapter_id: scan.adapter_id, symbol: row.symbol, timeframe: "1d",
              })}>{row.symbol}</button></td>
              <td>{row.last_bar_at}</td><td>{display(row.metrics.last_close, 6)}</td>
              <td>{display(row.metrics.return_1_pct)}</td><td>{display(row.metrics.return_20_pct)}</td>
              <td>{display(row.metrics.rsi14_simple)}</td><td>{display(row.metrics.relative_volume20)}</td>
              <td>{display(row.metrics.mfi14)}</td><td>{display(row.metrics.obv_sample)}</td>
              <td>{display(row.metrics.accumulation_distribution_sample)}</td>
              <td>{display(row.metrics.vwap_typical_sample, 6)}</td>
              <td>{row.reasons.map(reason => PRESETS[reason as keyof typeof PRESETS] ?? reason).join(", ") || "—"}</td>
            </tr>
          ))}</tbody>
        </table></div>
        <p className="hint">Hacim göstergeleri seçili örneklemi ölçer. Kurumsal yatırımcı kimliği ve piyasa geneli likidite bilinmiyor.</p>
        <button type="button" className="secondary-button" onClick={() => exportScan(scan)}>CSV indir</button>
      </>}
      {scan.next_cursor && <button type="button" className="secondary-button" onClick={() => fetchPage(scan.next_cursor ?? "")}>Sonraki sayfa</button>}
    </>}
  </section>;
}
