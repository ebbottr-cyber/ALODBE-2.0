import { useState } from "react";
import { api } from "../api/client";
import { useApi } from "../api/useApi";
import { Badge } from "./Badge";
import { AUTO_STATE_LABELS } from "./TerminalHome";

function MarketPortfolio({ marketId }: { marketId: string }) {
  const { data, error } = useApi(api.dashboard, 15000);
  if (error) return <p className="error">Portföy: {error}</p>;
  if (!data) return <p>Portföy yükleniyor…</p>;
  const market = data.markets.find((m) => m.id === marketId);
  if (!market) return <p>Motor kaydı bulunamadı.</p>;
  const account = market.auto_account;
  const money = (value: string) => `${Number.isFinite(Number(value)) ? Number(value).toLocaleString("tr-TR", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : "—"} ${account?.currency ?? ""}`;
  return <section className="market-portfolio"><h3>Paper portföyü</h3><dl>
    <dt>Motor</dt><dd>{AUTO_STATE_LABELS[market.auto_paper] ?? market.auto_paper}</dd>
    <dt>Strateji</dt><dd>{market.strategy}</dd>
    <dt>AI modeli</dt><dd>{market.ai_model.status === "MODEL_NOT_CONNECTED" ? "Bağlı değil" : "Terfi edilmiş model; çıkarım bağlı değil"}</dd>
    <dt>Model kimliği</dt><dd>{market.promoted_ai_model?.model_id ?? "—"}</dd>
    <dt>İşlem engelleri</dt><dd>{market.blockers.length ? market.blockers.join(" · ") : market.no_trade_reason ?? "Raporlanan engel yok"}</dd>
    <dt>Drawdown</dt><dd>{account ? account.drawdown_pct + "%" : "—"}</dd>
    <dt>Portföy değeri</dt><dd>{account ? money(account.equity) : "Hesap bağlı değil"}</dd>
    <dt>Günlük K/Z</dt><dd>{account?.daily_pnl != null ? money(account.daily_pnl) : "Bilinmiyor"}</dd>
    <dt>Toplam K/Z</dt><dd>{account ? money(account.total_pnl) : "—"}</dd>
    <dt>Açık işlemler</dt><dd>{market.history.open_trades}</dd>
    <dt>Kapanan işlemler</dt><dd>{market.history.closed_trades}</dd>
    <dt>Akademi geri bildirimi</dt><dd>{market.academy_feedback_count}</dd>
  </dl><p className="hint">Paper hesap verileri; canlı fiyat akışı değildir.</p>
    <h3>Açık paper pozisyonları</h3>
    {data.portfolio.positions.filter(p => p.market_id === marketId).length === 0 ? <p>Gösterilecek iç pozisyon yok.</p> : <div className="scroll"><table><thead><tr><th>Sembol</th><th>Adet</th><th>Ortalama fiyat</th><th>Son kayıtlı fiyat</th><th>K/Z</th></tr></thead><tbody>{data.portfolio.positions.filter(p => p.market_id === marketId).map(p => <tr key={p.account_id + ":" + p.symbol}><td>{p.symbol}</td><td>{p.quantity}</td><td>{p.avg_price} {p.currency}</td><td>{p.last_fill_price} {p.currency}</td><td>{p.unrealized_pnl_last_fill} {p.currency}</td></tr>)}</tbody></table></div>}
    {data.portfolio.positions_truncated && <p className="hint">Pozisyon listesi sınırlıdır.</p>}
    <h3>Motor ve risk</h3><dl><dt>Son sinyal</dt><dd>{market.worker.last_signal ?? "—"}</dd><dt>Son fiyat zamanı</dt><dd>{market.worker.last_price_at ?? "—"}</dd><dt>Risk durdurma</dt><dd>{market.risk.kill_switch_active ? "Aktif" : "Pasif"}</dd></dl>
    </section>;
}

function EtreObservation() {
  const { data, error } = useApi(api.etreStatus, 5000);
  const statuses = {
    not_configured: "Bağlı değil",
    fresh_report: "Güncel worker raporu (bağımsız doğrulama bekliyor)",
    stale: "Rapor eski",
    worker_not_running: "Worker çalışıyor olarak raporlanmadı",
    unavailable_or_invalid: "Rapor okunamadı veya geçersiz",
  };
  return (
    <div>
      <h3>ETRE Leveraged Trend</h3>
      {error && <p className="error">{error}</p>}
      {!data && !error && <p>ETRE durumu yükleniyor…</p>}
      {data && !error && (
        <>
          <p>{statuses[data.status]}</p>
          {data.status === "fresh_report" && (
            <p>Tarama döngüsü: {data.cycle_fresh ? "Güncel" : "Eski veya bilinmiyor"} · Yeni giriş: {data.entry_ready_reported ? "Worker raporuna göre hazır" : "Hazır değil"}</p>
          )}
          {data.status === "fresh_report" && data.summary && (
            <dl>
              <dt>Raporlanan özsermaye</dt><dd>{data.summary.equity ?? "Bilinmiyor"} USDT</dd>
              <dt>Gerçekleşen K/Z</dt><dd>{data.summary.realized_pnl ?? "Bilinmiyor"} USDT</dd>
              <dt>Açık pozisyon</dt><dd>{data.summary.open_positions ?? "Bilinmiyor"}</dd>
            </dl>
          )}
          <p className="hint">Salt okunur. Merkezi risk bağlantısı henüz tamamlanmadı.</p>
        </>
      )}
    </div>
  );
}

function BealodObservation() {
  const { data, error } = useApi(api.bealodShadow, 10000);
  return (
    <div>
      <h3>BEALOD SMA 3/5</h3>
      {error && <p className="error">{error}</p>}
      {!data && !error && <p>Gözlem durumu yükleniyor…</p>}
      {data && !error && (
        <>
          <p>Tarayıcı: {data.worker_running ? "Çalışıyor" : "Kapalı"} · Kaynak: {data.source_configured ? "Yapılandırıldı" : "Bağlı değil"}</p>
          <dl>
            <dt>Azami açık pozisyon</dt><dd>{data.max_open_positions}</dd>
            <dt>Referans işlem bütçesi</dt><dd>{data.reference_entry_budget_usd} USD</dd>
            <dt>İzlenen mint</dt><dd>{data.watches.length}</dd>
          </dl>
          {data.watches.map((w) => (
            <div key={w.mint}>
              <p title={w.mint}>{w.mint.slice(0, 8)}… · {w.decision.state}</p>
              <p className="hint">{w.decision.reason} · {w.decision.observations} gözlem</p>
            </div>
          ))}
          <p className="hint">Yalnızca gözlem ve araştırma sinyali. İşlem yürütme kapalı.</p>
        </>
      )}
    </div>
  );
}

export function MarketsPanel() {
  const [selected, setSelected] = useState<string | null>(null);
  const { data, error } = useApi(api.markets, 60000);
  if (error) return <p className="error">{error}</p>;
  if (!data) return <p>Yükleniyor…</p>;
  return (
    <section aria-label="Piyasa terminalleri">
      <h2>Piyasa terminalleri</h2>
      <nav className="market-status-strip" aria-label="Piyasa seçimi">
        <button className="secondary-button" aria-pressed={selected === null} onClick={() => setSelected(null)}>Tüm piyasalar</button>
        {data.map((m) => <button key={m.id} className="secondary-button" aria-pressed={selected === m.id} onClick={() => setSelected(m.id)}>{m.name}</button>)}
      </nav>
      <div className="grid">
      {data.filter((m) => selected === null || m.id === selected).map((m) => (
        <article className="card" key={m.id} data-testid={`market-${m.id}`}>
          <h3>{m.name}</h3>
          <p>
            Geçmiş veri: <Badge value={m.state} />{" "}
            <Badge value={m.is_24_7 || m.session_open_now ? "open" : "closed"} />
          </p>
          <dl>
            <dt>İşlem fiyatı kaynağı</dt><dd>{m.id === "binance_futures" ? "ETRE dış worker (ayrı durum)" : m.execution_quote_configured ? "Yapılandırıldı (sağlık ayrıca doğrulanmalı)" : "Bağlı değil — işlem kapalı"}</dd>
            <dt>Para birimi</dt><dd>{m.quote_currency}</dd>
            <dt>Seans</dt>
            <dd>{m.session ? `${m.session.open.slice(0, 5)}–${m.session.close.slice(0, 5)} (${m.timezone})` : "7/24"}</dd>
            <dt>Açığa satış</dt><dd>{m.supports_short ? "Destekleniyor" : "Yok"}</dd>
            <dt>Maks. kaldıraç</dt><dd>{m.max_leverage}x</dd>
          </dl>
          {selected === m.id && <MarketPortfolio marketId={m.id} />}
          {m.id === "binance_futures" && <EtreObservation />}
          {m.id === "bealod_solana" && <BealodObservation />}
          <ul className="notes">{m.notes.map((n) => <li key={n}>{n}</li>)}</ul>
        </article>
      ))}
      </div>
    </section>
  );
}
