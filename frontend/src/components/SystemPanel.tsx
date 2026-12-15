import { api } from "../api/client";
import { useApi } from "../api/useApi";
import { Badge } from "./Badge";

export function SystemPanel() {
  const { data, error, loading } = useApi(api.health, 15000);
  if (error) return <p className="error">Backend'e ulaşılamadı: {error}</p>;
  if (loading && !data) return <p>Yükleniyor…</p>;
  if (!data) return null;
  return (
    <section className="grid">
      <div className="card">
        <h3>Sistem</h3>
        <dl>
          <dt>Durum</dt>
          <dd><Badge value={data.status} /></dd>
          <dt>Sürüm</dt>
          <dd>{data.version} · {data.foundation}</dd>
          <dt>İşlem modu</dt>
          <dd><strong>PAPER</strong> (gerçek emir yok)</dd>
          <dt>Kill switch</dt>
          <dd>{data.kill_switch_active ? <span className="badge bad">Aktif</span> : "Pasif"}</dd>
          <dt>Veritabanı</dt>
          <dd><Badge value={data.database.ok ? "ok" : "fail"} /> {data.database.journal_mode} · şema v{data.database.schema_version}</dd>
          <dt>AI Ofis</dt>
          <dd><Badge value={data.ai_office} /></dd>
          <dt>Çalışma süresi</dt>
          <dd>{Math.round(data.uptime_seconds)} sn</dd>
          <dt>Çalışma ortamı</dt>
          <dd>Python {data.runtime.python} · port {data.runtime.port}</dd>
        </dl>
      </div>
      <div className="card">
        <h3>Kontroller</h3>
        <ul className="plain">
          {Object.entries(data.checks).map(([k, v]) => (
            <li key={k}><Badge value={v} /> {k}</li>
          ))}
        </ul>
        <h3>Veri kaynakları</h3>
        <ul className="plain">
          {data.data_sources.map((s) => (
            <li key={s.id}><Badge value={s.state} /> {s.id} <small>{s.detail}</small></li>
          ))}
        </ul>
      </div>
    </section>
  );
}
