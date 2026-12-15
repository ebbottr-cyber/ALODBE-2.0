import { api } from "../api/client";
import { useApi } from "../api/useApi";
import { Badge } from "./Badge";

function money(value: string | number, currency: string) {
  return `${value} ${currency}`;
}

export const BLOCKER_LABELS: Record<string, string> = {
  execution_managed_by_external_etre: "Emirler dış ETRE worker'ında",
  etre_central_risk_not_linked: "ETRE merkezi riske bağlı değil",
  bealod_observation_scan_not_running: "BEALOD gözlem taraması çalışmıyor",
  bealod_size_quote_provider_missing: "Boyutlu havuz kotasyonu kaynağı yok",
  bealod_paper_cycle_not_scheduled: "Paper döngüsü zamanlanmadı",
  execution_quote_source_not_configured: "Sunucu fiyat kaynağı bağlı değil",
  equity_auto_paper_scheduler_not_implemented: "Otomatik Paper zamanlayıcısı yok",
};

const NEWS_LABELS = {
  not_configured: "Haber kaynağı henüz bağlı değil.",
  stale: "Haber kaydı güncel değil.",
  invalid: "Haber kaydı geçersiz.",
  local_snapshot: "Yerel haber kaydı",
};

export function TerminalHome({ navigate }: { navigate: (tab: "markets" | "paper" | "ai" | "office" | "equity") => void }) {
  const { data, error, loading, reload } = useApi(api.dashboard, 15000);
  if (error) return <section className="card"><h2>Terminal özeti</h2><p role="alert" className="error">Durum alınamadı: {error}</p><button onClick={reload}>Tekrar dene</button></section>;
  if (!data || !data.portfolio) return <p>{loading ? "Terminal yükleniyor…" : "Terminal özeti mevcut değil."}</p>;
  const { portfolio, academy, office, etre, bealod, news } = data;
  const ready = academy.integrations.filter((i) => i.status === "ready").length;
  return (
    <section className="terminal-home">
      <div className="terminal-heading">
        <div><p className="eyebrow">ALODBE / PAPER TERMINAL</p><h2>Genel görünüm</h2><p className="hint">Son okuma: {new Date(data.observed_at).toLocaleString("tr-TR")}</p></div>
        <button className="secondary-button" onClick={reload}>Yenile</button>
      </div>
      <div className="market-strip" aria-label="Piyasa durum şeridi">
        {data.markets.map((m) => (
          <button key={m.id} onClick={() => navigate("markets")} className="market-tile">
            <strong>{m.name}</strong>
            <span>{m.session_open_now ? "Planlı seans açık" : "Planlı seans kapalı"}</span>
            <Badge value={m.state} />
            <span className="hint">Otomatik Paper: {m.auto_paper === "RUNNING" ? "çalışıyor" : "kapalı"} · {m.open_positions} açık pozisyon</span>
            {m.auto_paper !== "RUNNING" && m.blockers.length > 0 && (
              <span className="hint">İşlem yok: {m.blockers.map((b) => BLOCKER_LABELS[b] ?? b).join("; ")}</span>
            )}
          </button>
        ))}
      </div>
      <div className="terminal-columns">
        <article className="card terminal-wide">
          <div className="terminal-card-head"><h3>İç Paper portföyü</h3><button className="secondary-button" onClick={() => navigate("paper")}>Hesaplar</button></div>
          {portfolio.totals_by_currency.length === 0 && <p>Henüz iç Paper hesabı yok.</p>}
          <div className="balance-grid">
            {portfolio.totals_by_currency.map((total) => (
              <div key={total.currency} className="balance-tile">
                <p className="eyebrow">{total.currency} · SON İŞLEM DEĞERİ</p>
                <strong className="balance-value">{money(total.equity, total.currency)}</strong>
                <dl><dt>Nakit</dt><dd>{money(total.cash, total.currency)}</dd><dt>Toplam K/Z*</dt><dd className={total.net_pnl_last_fill.startsWith("-") ? "negative" : total.net_pnl_last_fill === "0" ? "" : "positive"}>{money(total.net_pnl_last_fill, total.currency)}</dd><dt>Açık pozisyon</dt><dd>{total.open_positions}</dd></dl>
              </div>
            ))}
          </div>
          <p className="hint">* Başlangıç sermayesine göre, son dolum fiyatından hesaplanır; canlı piyasa değeri değildir. Günlük özsermaye değişimi: bilinmiyor. Para birimleri birleştirilmez. ETRE dış hesapları dahil değildir.</p>
          <div className="scroll">
            <table><thead><tr><th>Hesap</th><th>Piyasa</th><th>Değer*</th><th>K/Z*</th></tr></thead><tbody>
              {portfolio.accounts.map((a) => <tr key={a.id}><td>{a.name}</td><td>{a.market_id}</td><td>{money(a.equity, a.currency)}</td><td>{money(a.net_pnl_last_fill, a.currency)}</td></tr>)}
            </tbody></table>
          </div>
        </article>
        <article className="card">
          <div className="terminal-card-head"><h3>AI sağlığı</h3><button className="secondary-button" onClick={() => navigate("ai")}>Academy</button></div>
          <strong className="balance-value">{ready} / {academy.integrations.length}</strong><p className="hint">Kurulu ve adaptörü hazır entegrasyon; eğitilmiş model sayısı değil.</p>
          <div className="ai-status-list">{academy.integrations.map((i) => <div key={i.id}><span>{i.id}</span><Badge value={i.status}/></div>)}</div>
          <dl><dt>Bekleyen eğitim</dt><dd>{academy.jobs.queued}</dd><dt>Çalışan eğitim</dt><dd>{academy.jobs.running}</dd><dt>Tamamlanan görev</dt><dd>{academy.jobs.succeeded}</dd><dt>Başarısız görev</dt><dd>{academy.jobs.failed}</dd></dl>
          <p>Model işlem yetkisi: kapalı.</p>
          {data.research_resources && <dl>
            <dt>Kullanılabilir RAM</dt><dd>{data.research_resources.available_mib ?? "Bilinmiyor"} MiB</dd>
            <dt>Araştırma durumu</dt><dd>{data.research_resources.admission_allowed ? "Hazır" : data.research_resources.reason}</dd>
          </dl>}
        </article>
        <article className="card terminal-wide">
          <h3>Açık pozisyonlar · {portfolio.position_count}</h3>
          {portfolio.positions.length === 0 ? <p>İç hesaplarda açık pozisyon yok.</p> : (
            <div className="scroll"><table><thead><tr><th>Piyasa</th><th>Enstrüman</th><th>Adet</th><th>Ortalama</th><th>Son dolum</th><th>K/Z*</th></tr></thead><tbody>
              {portfolio.positions.map((p) => <tr key={`${p.account_id}:${p.symbol}`}><td>{p.market_id}</td><td>{p.symbol}</td><td>{p.quantity}</td><td>{money(p.avg_price,p.currency)}</td><td>{money(p.last_fill_price,p.currency)}</td><td>{money(p.unrealized_pnl_last_fill,p.currency)}</td></tr>)}
            </tbody></table></div>
          )}
          {portfolio.positions_truncated && <p className="hint">Son 100 açık pozisyon gösteriliyor; portföy toplamı tüm iç pozisyonları kapsar.</p>}
          <p className="hint">* Son doluma göre gerçekleşmemiş K/Z; dış ETRE pozisyonları bu tabloda yer almaz.</p>
        </article>
        <article className="card">
          <h3>AI Office ve güvenlik</h3>
          <dl><dt>Ofis bağlantısı</dt><dd><Badge value={office.state}/></dd><dt>LLM</dt><dd>{office.health?.llm ?? "Bilinmiyor"}</dd><dt>Ajan doğrulaması</dt><dd>Bekliyor</dd><dt>İç kill switch</dt><dd>{data.internal_kill_switch_active ? "Aktif" : "Pasif"}</dd><dt>Gerçek emirler</dt><dd>Kapalı</dd></dl>
          <button className="secondary-button" onClick={() => navigate("office")}>Ofis ayrıntıları</button>
          <p className="hint">İç kill switch dış ETRE motorunu kontrol etmez.</p>
        </article>
        <article className="card">
          <h3>Binance · ETRE</h3>
          <p>Worker raporu: {etre.status}</p>
          <p>Tarama döngüsü: {etre.cycle_fresh ? "Güncel rapor" : "Doğrulanmadı"}</p>
          {etre.status === "fresh_report" && etre.summary && <dl><dt>Raporlanan özsermaye</dt><dd>{etre.summary.equity === null ? "Bilinmiyor" : money(etre.summary.equity, "USDT")}</dd><dt>Raporlanan gerçekleşen K/Z</dt><dd>{etre.summary.realized_pnl === null ? "Bilinmiyor" : money(etre.summary.realized_pnl, "USDT")}</dd><dt>Açık pozisyon</dt><dd>{etre.summary.open_positions ?? "Bilinmiyor"}</dd></dl>}
          <p className="hint">Dış worker beyanı; bağımsız hesap/kimlik denetimi değildir. İç portföye eklenmez.</p>
        </article>
        <article className="card">
          <h3>BEALOD · Solana</h3>
          <dl><dt>Gözlem tarayıcısı</dt><dd>{bealod.worker_running ? "Çalışıyor" : "Kapalı"}</dd><dt>İzlenen coin</dt><dd>{bealod.watches.length}</dd><dt>Pozisyon sınırı</dt><dd>{bealod.max_open_positions}</dd><dt>Paper yürütme</dt><dd>Kapalı</dd></dl>
          <button className="secondary-button" onClick={() => navigate("markets")}>Piyasa ayrıntıları</button>
        </article>
        <article className="card">
          <h3>Piyasa haberleri</h3>
          <p>{NEWS_LABELS[news.status]}</p>
          {news.status === "local_snapshot" && <>
            <p className="hint">{news.source} · {news.updated_at} · Yayıncı bağımsız doğrulanmadı.</p>
            {news.items.length === 0 && <p>Güncel haber kaydı yok.</p>}
            {news.items.map((n) => <div className="news-item" key={n.url}><a href={n.url} target="_blank" rel="noopener noreferrer">{n.title}</a><p className="hint">{n.publisher} · {new Date(n.published_at).toLocaleString("tr-TR")}</p></div>)}
          </>}
        </article>
      </div>
    </section>
  );
}
