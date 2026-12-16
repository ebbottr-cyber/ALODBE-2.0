import { api } from "../api/client";
import { useApi } from "../api/useApi";
import { Badge } from "./Badge";
import { AcademyTrainingPanel } from "./AcademyTrainingPanel";
import { AcademyLearningPanel } from "./AcademyLearningPanel";

export function AIPanel() {
  const { data, error } = useApi(api.integrations);
  if (error) return <p className="error">{error}</p>;
  if (!data) return <p>Yükleniyor…</p>;
  const ready = data.filter((i) => i.status === "ready").length;
  return (
    <section>
      <p className="hint">
        AI Academy: {data.length} entegrasyon tanımlı, {ready} tanesi kullanıma hazır. Hazır olmayan
        entegrasyonla eğitim başlatılamaz.
      </p>
      <div className="grid">
        {data.map((i) => (
          <article className="card" key={i.id} data-testid={`ai-${i.id}`}>
            <h3>{i.name}</h3>
            <p><Badge value={i.status} /></p>
            <p>{i.role}</p>
            <p className="hint">Yetenekler: {i.capabilities.join(", ")} · Lisans: {i.license}</p>
            {i.status !== "ready" && <code>{i.install_hint}</code>}
          </article>
        ))}
      </div>
      <AcademyTrainingPanel integrations={data} />
      <AcademyLearningPanel />
      <ResearchFeedback />
    </section>
  );
}


function ResearchFeedback() {
  const { data, error, loading } = useApi(api.academyFeedback, 60_000);
  return <article className="card">
    <h3>Academy geri bildirim kayıtları</h3>
    {loading && !data && <p role="status">Yükleniyor…</p>}
    {error && <p role="alert" className="error">{error}</p>}
    {data && <>
      <p className="hint">Kaynak Academy V2. Her kipte en fazla son 25 kayıt. Para birimleri birleştirilmez.</p>
      {[
        { mode: "Canlı kotasyonlu Paper", rows: data.live_paper.filter(item => !item.fixture) },
        { mode: "Gecikmeli Paper", rows: (data.delayed_paper ?? []).filter(item => !item.fixture) },
        { mode: "Tarihsel oynatma", rows: data.replay },
      ].map(group => <details key={group.mode}>
        <summary>{group.mode} · {group.rows.length} kayıt</summary>
        {group.rows.length > 0 && <div className="scroll"><table>
          <thead><tr><th>Kayıt</th><th>Piyasa</th><th>Sembol</th><th>Strateji</th></tr></thead>
          <tbody>{group.rows.map(row => <tr key={row.id}>
            <td>{row.id}</td><td>{row.market_id}</td><td>{row.symbol}</td><td>{row.strategy_id}</td>
          </tr>)}</tbody>
        </table></div>}
      </details>)}
    </>}
  </article>;
}
