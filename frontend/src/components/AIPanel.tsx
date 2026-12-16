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
    </section>
  );
}
