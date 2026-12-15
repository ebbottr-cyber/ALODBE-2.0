import { api } from "../api/client";
import { useApi } from "../api/useApi";
import { Badge } from "./Badge";

export function MarketsPanel() {
  const { data, error } = useApi(api.markets, 60000);
  if (error) return <p className="error">{error}</p>;
  if (!data) return <p>Yükleniyor…</p>;
  return (
    <section className="grid">
      {data.map((m) => (
        <article className="card" key={m.id} data-testid={`market-${m.id}`}>
          <h3>{m.name}</h3>
          <p>
            Geçmiş veri: <Badge value={m.state} />{" "}
            <Badge value={m.is_24_7 || m.session_open_now ? "open" : "closed"} />
          </p>
          <dl>
            <dt>İşlem fiyatı kaynağı</dt><dd>{m.execution_quote_configured ? "Yapılandırıldı (sağlık ayrıca doğrulanmalı)" : "Bağlı değil — işlem kapalı"}</dd>
            <dt>Para birimi</dt><dd>{m.quote_currency}</dd>
            <dt>Seans</dt>
            <dd>{m.session ? `${m.session.open.slice(0, 5)}–${m.session.close.slice(0, 5)} (${m.timezone})` : "7/24"}</dd>
            <dt>Açığa satış</dt><dd>{m.supports_short ? "Destekleniyor" : "Yok"}</dd>
            <dt>Maks. kaldıraç</dt><dd>{m.max_leverage}x</dd>
          </dl>
          <ul className="notes">{m.notes.map((n) => <li key={n}>{n}</li>)}</ul>
        </article>
      ))}
    </section>
  );
}
