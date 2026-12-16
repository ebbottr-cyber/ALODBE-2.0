import { useState } from "react";
import { api } from "../api/client";
import { downloadCsv, textCell } from "../utils/csv";

type Report = { title: string; source: string; received: string; method: string; limits: string; rows: string[][] };

export function ReportsPanel() {
  const [report, setReport] = useState<Report>();
  const [kind, setKind] = useState("coverage");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();

  async function generate() {
    if (busy) return;
    setBusy(true);
    setReport(undefined);
    setError(undefined);
    try {
      if (kind === "coverage") {
        const data = await api.history();
        setReport({
          title: "V131 veri kapsamı", source: "/api/data/history · V131 türetilmiş katalog",
          received: new Date().toISOString(), method: "Piyasa ve venue bazında farklı enstrüman ve mum sayısı.",
          limits: data.markets === null
            ? `UNAVAILABLE · Katalog ${data.catalog?.state ?? "NOT_CONFIGURED"}`
            : "Takvim boşlukları ve kurumsal işlemler bu ölçüme dahil değildir.",
          rows: (data.markets ?? []).map(row => [`${row.market} / ${row.venue}`, `${row.instruments} enstrüman · ${row.bars} mum`]),
        });
      } else {
        const data = await api.risk();
        setReport({
          title: "Paper risk limitleri", source: "/api/risk · ALODBE SQLite risk yapılandırması",
          received: new Date().toISOString(), method: "Piyasaya özgü limitlerin ve mevcut kill switch durumunun anlık okuması.",
          limits: "Kapsam ALODBE Paper. Dış ETRE, kullanıcı pozisyon riski, VaR ve Expected Shortfall için bu endpoint veri sağlamıyor.",
          rows: [["Kill switch", data.kill_switch_active ? "Aktif" : "Pasif"],
            ...Object.entries(data.limits).map(([market, limit]) => [
              market, `Maksimum kaldıraç ${limit.max_leverage}× · Günlük kayıp limiti ${limit.max_daily_loss}`,
            ])],
        });
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  return <section>
    <div className="card report-tools">
      <h2>Araştırma Raporları</h2>
      <div className="form-row">
        <label>Rapor <select value={kind} disabled={busy} onChange={event => {
          setKind(event.target.value); setReport(undefined); setError(undefined);
        }}>
          <option value="coverage">V131 veri kapsamı</option><option value="risk">Paper risk limitleri</option>
        </select></label>
        <button type="button" disabled={busy} onClick={generate}>{busy ? "Hazırlanıyor…" : "Rapor oluştur"}</button>
        {report && <>
          <button className="secondary-button" type="button" onClick={() => downloadCsv("alodbe-research-report.csv", [
            ["Rapor", report.title], ["Kaynak", report.source], ["Alınma zamanı UTC", report.received],
            ["Yöntem", report.method], ["Sınırlar", report.limits], ...report.rows,
          ].map(row => row.map(textCell).join(",")))}>CSV indir</button>
          <button className="secondary-button" type="button" onClick={() => window.print()}>Yazdır / PDF</button>
        </>}
      </div>
      {error && <p role="alert" className="error">{error}</p>}
    </div>
    {report && <article className="card printable-report" aria-live="polite">
      <h2>{report.title}</h2>
      <dl><dt>Kaynak</dt><dd>{report.source}</dd><dt>Alınma zamanı (UTC)</dt><dd>{report.received}</dd>
        <dt>Yöntem</dt><dd>{report.method}</dd><dt>Sınırlar</dt><dd>{report.limits}</dd></dl>
      {report.rows.length > 0 && <div className="scroll"><table>
        <thead><tr><th>Kapsam</th><th>Bulgular</th></tr></thead>
        <tbody>{report.rows.map(([key, value]) => <tr key={key}><th>{key}</th><td>{value}</td></tr>)}</tbody>
      </table></div>}
    </article>}
  </section>;
}
