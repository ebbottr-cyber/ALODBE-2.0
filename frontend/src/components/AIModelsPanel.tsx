import { api } from "../api/client";
import { useApi } from "../api/useApi";
import { Badge } from "./Badge";

/** AI tools and model versions: real adapters vs. tools that are not integrated. */
export function AIModelsPanel() {
  const integrations = useApi(api.integrations);
  const missing = useApi(api.notIntegrated);
  const models = useApi(api.models, 30000);
  return (
    <section>
      <p className="hint">
        Kurulu kütüphane eğitilmiş model demek değildir. Hiçbir model risk motorunu geçemez ve onaysız model işlem
        motoruna bağlanmaz; terfi ve geri alma operatör kararıdır.
      </p>
      <article className="card">
        <h3>Entegrasyonlar</h3>
        {integrations.error && <p className="error">{integrations.error}</p>}
        <div className="scroll"><table>
          <thead><tr><th>Araç</th><th>Durum</th><th>Adaptör</th><th>Yetenek</th></tr></thead>
          <tbody>
            {(integrations.data ?? []).map((i) => (
              <tr key={i.id}><td>{i.name}</td><td><Badge value={i.status} /></td><td>{i.adapter_implemented ? "gerçek adaptör" : "yok"}</td><td>{i.capabilities.join(", ")}</td></tr>
            ))}
            {(missing.data ?? []).map((m) => (
              <tr key={m.id}><td>{m.name}</td><td><Badge value="not_integrated" /></td><td>entegre değil</td><td className="hint">{m.reason}</td></tr>
            ))}
          </tbody>
        </table></div>
      </article>
      <article className="card">
        <h3>Model sürümleri (piyasa başına ayrı)</h3>
        {(models.data ?? []).length === 0 ? <p className="hint">Kayıtlı model yok.</p> : (
          <div className="scroll"><table>
            <thead><tr><th>Model</th><th>Piyasa</th><th>Araç</th><th>Sürüm</th><th>Durum</th></tr></thead>
            <tbody>
              {(models.data ?? []).map((m) => (
                <tr key={m.id}><td>{m.name}</td><td>{m.market_id}</td><td>{m.integration}</td><td>v{m.version}</td><td><Badge value={m.status} /></td></tr>
              ))}
            </tbody>
          </table></div>
        )}
      </article>
    </section>
  );
}
