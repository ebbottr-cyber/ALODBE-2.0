import { useState } from "react";
import { api } from "../api/client";
import type { NewsRegion } from "../api/types";
import { useApi } from "../api/useApi";

const REGIONS = { tr: "Türkiye", europe: "Avrupa", us: "ABD", binance_usdm: "Binance USD-M", solana: "Solana" } as const;
const EVENTS = {
  rates: "Faiz kararları",
  liquidity: "Likidite ve düzenleme",
  economic_data: "Ekonomik veri",
  announcement: "Genel duyuru",
} as const;
const SOURCE = { ready: "Erişilebilir", stale: "Son başarılı okuma", unavailable: "Erişilemiyor", not_approved: "Kullanım izni tanımlı değil" } as const;

export function NewsPanel() {
  const [region, setRegion] = useState<NewsRegion>();
  return <section className="card">
    <div className="terminal-card-head">
      <h2>Haber Merkezi</h2>
      <label>Haber akışı
        <select value={region ?? ""} onChange={(event) => setRegion((event.target.value || undefined) as NewsRegion | undefined)}>
          <option value="">Tüm akışlar</option>
          {Object.entries(REGIONS).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
        </select>
      </label>
    </div>
    <NewsFeedList key={region ?? "all"} region={region} />
  </section>;
}

export function NewsFeedList({ region, compact = false }: { region?: NewsRegion; compact?: boolean }) {
  const { data, error, loading, reload } = useApi(() => api.news(region), compact ? 180_000 : 60_000);
  const [filter, setFilter] = useState("all");
  const since = Date.parse(data?.observed_at ?? "") - 86_400_000;
  const items = (data?.items ?? []).filter(item => {
    if (filter === "all") return true;
    if (filter === "impact") return item.strategy_impact != null;
    if (filter === "recent") return item.published_at !== null && Date.parse(item.published_at) >= since &&
      item.source_state !== "stale";
    return item.event_kind === filter;
  });
  return <>
    <div className="terminal-card-head">
      {!compact && <label>Olay türü
        <select value={filter} onChange={(event) => setFilter(event.target.value)}>
          <option value="all">Tüm duyurular</option>
          <option value="recent">Son 24 saat (saati bilinen)</option>
          {Object.entries(EVENTS).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
          <option value="impact">Strateji değerlendirmesi var</option>
        </select>
      </label>}
      <button type="button" className="secondary-button" onClick={reload} disabled={loading}>Haberleri yenile</button>
    </div>
    {loading && !data && <p role="status">Haberler yükleniyor…</p>}
    {error && <p role="alert" className="error">Haberler alınamadı: {error}</p>}
    {data && !error && <>
      <details className="market-details">
        <summary>Kaynak durumu</summary>
        <ul className="plain">{data.sources.map(source => <li key={source.id}>
          {source.publisher} · {SOURCE[source.status]}
          {source.fetched_at && ` · ${new Date(source.fetched_at).toLocaleString("tr-TR")}`}
        </li>)}</ul>
      </details>
      {items.length === 0 && <p>Bu seçim için gösterilebilen duyuru yok.</p>}
      {items.length > 0 && <ul className="plain news-feed">
        {items.slice(0, compact ? 5 : 50).map(item => <li key={item.url} className="news-item">
          <div className="hint">
            {item.publisher} · {EVENTS[item.event_kind]}
            {item.source_state === "stale" && " · Son başarılı okuma"}
          </div>
          <a href={item.url} rel="noopener noreferrer" target="_blank">{item.title}</a>
          <p className="hint">{item.published_at
            ? new Date(item.published_at).toLocaleString("tr-TR")
            : `${item.published_on} · Yayın saati verilmedi`}</p>
          {item.strategy_impact && <details>
            <summary>{item.strategy_impact.strategy_id} · Strateji değerlendirmesi</summary>
            <p>{item.strategy_impact.summary}</p>
            <p className="hint">Operatör kaydı · {item.strategy_impact.market_id.toUpperCase()} · {new Date(item.strategy_impact.evaluated_at).toLocaleString("tr-TR")}</p>
          </details>}
        </li>)}
      </ul>}
      {!compact && !data.items.some(item => item.strategy_impact) &&
        <p className="hint">Bu akışta haber stratejisinden gelen doğrulanabilir değerlendirme kaydı yok.</p>}
    </>}
  </>;
}
