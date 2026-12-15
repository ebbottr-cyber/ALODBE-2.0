import { api } from "../api/client";
import { useApi } from "../api/useApi";

export function OfficePanel() {
  const status = useApi(api.officeStatus, 15000);
  const snapshot = useApi(api.officeSnapshot, 30000);
  const data = status.data;
  return (
    <section className="grid">
      <article className="card">
        <h3>Mevcut Minimal AI Office</h3>
        {status.error && <p className="error">{status.error}</p>}
        {!data && !status.error && <p>Ofis durumu yükleniyor…</p>}
        {data && !status.error && (
          <dl>
            <dt>Sağlık bağlantısı</dt>
            <dd>{data.state === "health_reachable" ? "Sağlık yanıtı alındı" : data.state === "health_degraded" ? "Sağlık uyarısı" : "Bağlı değil"}</dd>
            <dt>Durum nedeni</dt><dd>{data.reason}</dd>
            <dt>Son kontrol (UTC)</dt><dd>{data.checked_at ?? "Henüz kontrol edilmedi"}</dd>
            <dt>Ofis sürümü</dt><dd>{data.health?.version ?? "Doğrulanmadı"}</dd>
            <dt>Ofisin bildirdiği model durumu</dt><dd>{data.health?.llm ?? "Bilinmiyor"}</dd>
            <dt>Ofisin bildirdiği veritabanı</dt><dd>{data.health?.db ?? "Bilinmiyor"}</dd>
            <dt>Ajan bağlantısı</dt><dd>Doğrulanmadı</dd>
            <dt>Karar alışverişi</dt><dd>Kapalı</dd>
          </dl>
        )}
        <button type="button" onClick={status.reload}>Durumu kontrol et</button>
        <p className="hint">Yalnızca mevcut ofisin yerel HTTPS sağlık bağlantısı. Yeni ofis veya model başlatılmaz. Ajan durumları tahmin edilmez.</p>
      </article>
      <article className="card">
        <h3>Ofisin okuyabileceği ALODBE durumu</h3>
        {snapshot.error && <p className="error">{snapshot.error}</p>}
        {snapshot.data && !snapshot.error && (
          <>
            <p className="hint">ALODBE tarafından üretilen anlık salt okunur özet; ofisin bu verileri okuduğu henüz doğrulanmadı.</p>
            <dl>
              <dt>İç kill switch</dt><dd>{snapshot.data.internal_kill_switch_active ? "Aktif" : "Pasif"}</dd>
              <dt>ETRE merkezi risk bağlantısı</dt><dd>Kapalı</dd>
              <dt>Bekleyen eğitim</dt><dd>{snapshot.data.training_job_counts.queued}</dd>
              <dt>Çalışan eğitim</dt><dd>{snapshot.data.training_job_counts.running}</dd>
              <dt>Tamamlanan eğitim</dt><dd>{snapshot.data.training_job_counts.succeeded}</dd>
              <dt>Başarısız eğitim</dt><dd>{snapshot.data.training_job_counts.failed}</dd>
            </dl>
            <table>
              <thead><tr><th>Piyasa</th><th>Durum</th><th>İç hesap</th></tr></thead>
              <tbody>{snapshot.data.markets.map((m) => (
                <tr key={m.id}><td>{m.id.toUpperCase()}</td><td>{m.state}</td><td>{m.paper_accounts_internal}</td></tr>
              ))}</tbody>
            </table>
          </>
        )}
        <p className="hint">Ofise özel erişim yalnızca bu özeti okuyabilir. Emir, risk değişikliği veya eğitim başlatma yetkisi yoktur.</p>
      </article>
    </section>
  );
}
