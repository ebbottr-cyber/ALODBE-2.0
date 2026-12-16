import { api } from "../api/client";
import { useApi } from "../api/useApi";
import { Badge } from "./Badge";
import type { TabId } from "../App";

function money(value: string | number, currency: string) {
  const amount = Number(value);
  if (!Number.isFinite(amount) || String(value).trim() === "") return "—";
  return `${new Intl.NumberFormat("tr-TR", { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(amount)} ${currency}`;
}

export const BLOCKER_LABELS: Record<string, string> = {
  execution_quote_source_not_configured: "Sunucu fiyat kaynağı bağlı değil",
  delayed_feed_missing: "İzinli gecikmeli gözlem dosyası yok",
  delayed_feed_empty: "Gecikmeli gözlem bulunamadı",
  delayed_feed_invalid: "Gecikmeli veri dosyası okunamadı",
  delayed_feed_duplicate_bar: "Gecikmeli akışta tekrar eden mum var",
  delayed_feed_identity_or_permission_mismatch: "Gecikmeli akış kimliği veya izin kaydı eşleşmedi",
  delayed_observation_stale: "Gecikmeli gözlem güncellik sınırını aştı",
  delayed_session_closed: "Düzenli işlem seansı kapalı",
  open_position_execution_mode_mismatch: "Açık pozisyonlar farklı bir Paper modunda",
  execution_mode_reactivation_required: "İşlem modu değişti, yeniden etkinleştirin",
  operator_quote_feed_missing: "Lisanslı fiyat akışı dosyası yok",
  operator_quote_feed_permission_missing: "Fiyat akışı izin kaydı yok",
  operator_quote_feed_source_identity_missing: "Fiyat akışı kaynak kimliği yok",
  auto_paper_universe_not_configured: "Otomatik Paper sembol listesi yok",
  etre_signal_contract_not_published: "ETRE sinyal sözleşmesi yayımlanmadı",
  etre_signal_unavailable: "ETRE sinyali okunamadı",
  etre_commit_not_verified: "ETRE sürümü doğrulanmadı",
  etre_worker_identity_missing: "ETRE worker kimliği yok",
  bealod_observation_source_not_approved: "Solana gözlem kaynağı onaylı değil",
  bealod_observation_scan_not_running: "BEALOD gözlem taraması çalışmıyor",
  bealod_size_quote_provider_not_configured: "Boyutlu havuz kotasyonu kaynağı yok",
  operator_activation_required: "Operatör etkinleştirmesi bekleniyor",
  worker_not_running: "Worker çalışmıyor",
  worker_heartbeat_stale: "Worker sinyal vermiyor",
  daily_bars_not_current: "Günlük veriler güncel değil",
  daily_history_missing: "Günlük geçmiş veri yok",
  calendar_coverage_expired: "Seans takvimi kapsamı bitti",
  corporate_action_review_required: "Kurumsal işlem incelemesi gerekli",
  signal_already_executed: "Sinyal zaten işlendi",
};

export const AUTO_STATE_LABELS: Record<string, string> = {
  STOPPED: "Durduruldu",
  WARMUP: "Isınıyor",
  READY: "Hazır",
  AUTO_PAPER_RUNNING: "Otomatik Paper çalışıyor",
  HOLD: "Bekle (sinyal yok)",
  RISK_STOP: "Risk durdurdu",
  DATA_STALE: "Veri güncel değil",
  BLOCKED: "Engelli",
  ERROR: "Hata",
};

const MARKET_TABS = ["bealod_solana", "binance_futures", "bist", "nasdaq", "nyse", "xetra"];

const MODEL_LABELS: Record<string, string> = {
  MODEL_NOT_CONNECTED: "Model bağlı değil",
  MODEL_PROMOTED_INFERENCE_NOT_CONNECTED: "Terfi edilmiş model; çıkarım bağlı değil",
};

function when(value: string | null) {
  return value ? new Date(value).toLocaleString("tr-TR") : "—";
}

function pnlClass(value: string | null) {
  if (value === null) return "";
  const amount = Number(value);
  if (!Number.isFinite(amount) || amount === 0) return "";
  return amount < 0 ? "negative" : "positive";
}

function label(reason: string | null) {
  if (!reason) return "—";
  return BLOCKER_LABELS[reason] ?? reason;
}

const NEWS_LABELS = {
  not_configured: "Haber kaynağı henüz bağlı değil.",
  stale: "Haber kaydı güncel değil.",
  invalid: "Haber kaydı geçersiz.",
  local_snapshot: "Yerel haber kaydı",
};

export function TerminalHome({ navigate }: { navigate: (tab: TabId) => void }) {
  const { data, error, loading, reload } = useApi(api.dashboard, 15000);
  if (error) return <section className="card"><h2>Terminal özeti</h2><p role="alert" className="error">Durum alınamadı: {error}</p><button onClick={reload}>Tekrar dene</button></section>;
  if (!data || !data.portfolio) return <p>{loading ? "Terminal yükleniyor…" : "Terminal özeti mevcut değil."}</p>;
  const { portfolio, academy, office, etre, bealod, news } = data;
  const ready = academy.integrations.filter((i) => i.status === "ready").length;
  return (
    <section className="terminal-home">
      <section className="market-status-strip" aria-label="Piyasa motor durumları">
        {data.markets.map((m) => (
          <button key={m.id} className="secondary-button" onClick={() => navigate(MARKET_TABS.includes(m.id) ? (m.id as TabId) : "markets")}>
            <strong>{m.name}</strong>
            <span>{AUTO_STATE_LABELS[m.auto_paper] ?? m.auto_paper}</span>
          </button>
        ))}
      </section>
      <div className="terminal-heading">
        <div><h2>Portföy merkezi</h2><p className="hint">Son okuma: {new Date(data.observed_at).toLocaleString("tr-TR")}</p></div>
        <button className="secondary-button" onClick={reload}>Yenile</button>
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
                <dl><dt>Nakit</dt><dd>{money(total.cash, total.currency)}</dd><dt>Toplam K/Z*</dt><dd className={pnlClass(total.net_pnl_last_fill)}>{money(total.net_pnl_last_fill, total.currency)}</dd><dt>Açık pozisyon</dt><dd>{total.open_positions}</dd></dl>
              </div>
            ))}
          </div>
          <p className="hint">* Başlangıç sermayesine göre, son dolum fiyatından hesaplanır; canlı piyasa değeri değildir. Günlük özsermaye değişimi: bilinmiyor. Para birimleri birleştirilmez. ETRE dış hesapları dahil değildir.</p>
          {portfolio.accounts.length > 0 && <div className="scroll">
            <table><thead><tr><th>Hesap</th><th>Piyasa</th><th>Değer*</th><th>K/Z*</th></tr></thead><tbody>
              {portfolio.accounts.map((a) => <tr key={a.id}><td>{a.name}</td><td>{a.market_id}</td><td>{money(a.equity, a.currency)}</td><td>{money(a.net_pnl_last_fill, a.currency)}</td></tr>)}
            </tbody></table>
          </div>}
        </article>
        <article className="card">
          <div className="terminal-card-head"><h3>AI sağlığı</h3><button className="secondary-button" onClick={() => navigate("ai")}>Academy</button></div>
          <strong className="balance-value">{ready} / {academy.integrations.length}</strong><p className="hint">Kurulu ve adaptörü hazır entegrasyon; eğitilmiş model sayısı değil.</p>
          <details className="market-details"><summary>Entegrasyonlar</summary>
            <div className="ai-status-list">{academy.integrations.map((i) => <div key={i.id}><span>{i.id}</span><Badge value={i.status}/></div>)}</div>
          </details>
          <dl><dt>Bekleyen eğitim</dt><dd>{academy.jobs.queued}</dd><dt>Çalışan eğitim</dt><dd>{academy.jobs.running}</dd><dt>Tamamlanan görev</dt><dd>{academy.jobs.succeeded}</dd><dt>Başarısız görev</dt><dd>{academy.jobs.failed}</dd></dl>
          {data.research_resources && <dl>
            <dt>Kullanılabilir RAM</dt><dd>{data.research_resources.available_mib ?? "Bilinmiyor"} MiB</dd>
            <dt>Araştırma durumu</dt><dd>{data.research_resources.admission_allowed ? "Hazır" : data.research_resources.reason}</dd>
          </dl>}
        </article>
        <section className="terminal-market-section" aria-label="Piyasa merkezleri">
          <h3>Piyasa merkezleri</h3>
      <div className="market-strip" aria-label="Piyasa durum şeridi">
        {data.markets.map((m) => (
          <article key={m.id} className="market-tile">
            <strong>{m.name}</strong>
            <span>{m.session_open_now ? "Planlı seans açık" : "Planlı seans kapalı"}</span>
            <Badge value={m.auto_paper} />
            <span className="hint">{AUTO_STATE_LABELS[m.auto_paper] ?? m.auto_paper}</span>
            <span className="hint">AI: {MODEL_LABELS[m.ai_model.status] ?? m.ai_model.status}</span>
            {m.auto_account ? (
              <span className="hint">
                Bakiye {money(m.auto_account.cash, m.auto_account.currency)} · Değer {money(m.auto_account.equity, m.auto_account.currency)} ·{" "}
                Günlük <span className={pnlClass(m.auto_account.daily_pnl)}>{m.auto_account.daily_pnl === null ? "bilinmiyor" : money(m.auto_account.daily_pnl, m.auto_account.currency)}</span> ·{" "}
                Toplam <span className={pnlClass(m.auto_account.total_pnl)}>{money(m.auto_account.total_pnl, m.auto_account.currency)}</span>
              </span>
            ) : (
              <span className="hint">Otomatik Paper hesabı bağlı değil</span>
            )}
            <span className="hint">{m.history.open_trades} açık · {m.history.closed_trades} kapanan işlem · Academy {m.academy_feedback_count}</span>
            <details className="market-details"><summary>Motor ayrıntıları</summary>
            <span className="hint">Strateji: {m.strategy}</span>
            <span className="hint">Son sinyal: {m.worker.last_signal ?? "—"} · Son döngü: {when(m.worker.last_cycle_at)} · Son fiyat: {when(m.worker.last_price_at)}</span>
            <span className="hint">Risk: {m.risk.kill_switch_active ? "kill switch aktif" : m.risk.trading_enabled ? "açık" : "işlem kapalı"}</span>
            {m.auto_paper !== "AUTO_PAPER_RUNNING" && (m.blockers.length > 0 || m.no_trade_reason) && (
              <span className="hint">İşlem yok: {(m.blockers.length > 0 ? m.blockers : [m.no_trade_reason]).map(label).join("; ")}</span>
            )}
            </details>
            <button className="secondary-button" onClick={() => navigate(MARKET_TABS.includes(m.id) ? (m.id as TabId) : "markets")}>Piyasaları incele</button>
          </article>
        ))}
      </div>
        </section>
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
          <dl><dt>Gözlem tarayıcısı</dt><dd>{bealod.worker_running ? "Çalışıyor" : "Kapalı"}</dd><dt>İzlenen coin</dt><dd>{bealod.watches.length}</dd><dt>Pozisyon sınırı</dt><dd>{bealod.max_open_positions}</dd><dt>Otomatik Paper</dt><dd>{AUTO_STATE_LABELS[data.markets.find((x) => x.id === "bealod_solana")?.auto_paper ?? "STOPPED"]}</dd></dl>
          <button className="secondary-button" onClick={() => navigate("bealod_solana")}>Piyasa ayrıntıları</button>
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
