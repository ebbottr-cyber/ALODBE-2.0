import { useState, type FormEvent } from "react";
import { api } from "../api/client";
import { useApi } from "../api/useApi";

type Quote = Awaited<ReturnType<typeof api.binanceQuote>>;
type Pools = Awaited<ReturnType<typeof api.solanaPools>>;

export function MarketObservations({ marketId }: { marketId: "binance_futures" | "bealod_solana" }) {
  const binance = marketId === "binance_futures";
  const observations = useApi(api.observationSources, 60_000);
  const [symbol, setSymbol] = useState("");
  const [side, setSide] = useState<"buy" | "sell">("buy");
  const [result, setResult] = useState<Quote | Pools>();
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const state = observations.data?.[marketId];
  const stream = observations.data?.binance_futures.stream;

  async function observe(event: FormEvent) {
    event.preventDefault();
    if (busy) return;
    setError(undefined);
    setResult(undefined);
    setBusy(true);
    try {
      setResult(await (binance ? api.binanceQuote(symbol.trim(), side) : api.solanaPools(symbol.trim())));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  return <>
    <article className="card">
      <h3>{binance ? "Binance USD-M kotasyon gözlemi" : "Solana havuz gözlemi"}</h3>
      {observations.error && <p role="alert" className="error">{observations.error}</p>}
      <p className="hint">Kaynak {state ? state.configured ? "Yapılandırılmış" : "NOT_CONFIGURED" : "UNKNOWN"}
        {binance && stream ? ` · WebSocket ${stream.state}` : ""}</p>
      {binance && <p className="hint">ETRE doğrulama durumu ayrı izlenir. Bu gözlemler ALODBE_TREND_V1 sinyal çıktısı veya emir değildir.</p>}
      <form className="form-row" onSubmit={observe}>
        <label>{binance ? "USD-M sembolü" : "Mint adresi"}
          <input disabled={busy} required maxLength={64} value={symbol} onChange={event => setSymbol(event.target.value)} />
        </label>
        {binance && <label>Defter tarafı <select disabled={busy} value={side} onChange={event => setSide(event.target.value as "buy" | "sell")}>
          <option value="buy">Ask</option><option value="sell">Bid</option>
        </select></label>}
        <button type="submit" disabled={busy || !state?.configured}>{busy ? "Okunuyor…" : "Gözlemi getir"}</button>
      </form>
      {error && <p role="alert" className="error">{error}</p>}
      {result && "price" in result && <p>{result.symbol} · {result.price} {result.currency} · {result.source_id} · {result.observed_at}</p>}
      {result && "pools" in result && <>
        <p className="hint">{result.mint} · Piyasa zaman damgası UNKNOWN</p>
        {result.pools.length === 0 && <p>Havuz bulunamadı.</p>}
        <div className="scroll"><table>
          <thead><tr><th>Havuz</th><th>USD fiyatı</th><th>Likidite (USD)</th><th>Kaynak</th><th>Alınma zamanı</th></tr></thead>
          <tbody>{result.pools.map(pool => <tr key={pool.pair_address}><td>{pool.pair_address}</td>
            <td>{pool.price_usd ?? "UNAVAILABLE"}</td><td>{pool.liquidity_usd ?? "UNAVAILABLE"}</td>
            <td>{pool.source_id}</td><td>{pool.retrieved_at}</td></tr>)}</tbody>
        </table></div>
      </>}
    </article>
    {!binance && <BealodCandidates />}
  </>;
}

function BealodCandidates() {
  const { data, error, loading } = useApi(api.bealodCandidates, 60_000);
  return <article className="card">
    <h3>BEALOD havuz taraması</h3>
    {loading && !data && <p role="status">Yükleniyor…</p>}
    {error && <p role="alert" className="error">{error}</p>}
    {data && !data.enabled && <p>NOT_CONFIGURED · {data.reason}</p>}
    {data?.enabled && <>
      <p className="hint">Kayıtlar son yapılan kontrole aittir. Holder yoğunluğu, likidite kilidi ve imzalı satış simülasyonu UNKNOWN.</p>
      {data.candidates.length === 0 && <p>Kayıtlı aday yok.</p>}
      {data.candidates.map(item => <details key={item.mint}>
        <summary>{item.symbol ?? item.mint} · {item.dex_id ?? "UNKNOWN"} · {item.status} · {item.checked_at ?? "UNKNOWN"}</summary>
        <dl className="kv">
          <dt>Mint</dt><dd>{item.mint}</dd><dt>Havuz</dt><dd>{item.pair_address}</dd>
          <dt>Likidite (USD)</dt><dd>{item.liquidity_usd ?? "UNKNOWN"}</dd>
          <dt>24s hacim (USD)</dt><dd>{item.volume_h24_usd ?? "UNKNOWN"}</dd>
          <dt>Mint yetkisi</dt><dd>{item.mint_authority ?? "UNKNOWN"}</dd>
          <dt>Dondurma yetkisi</dt><dd>{item.freeze_authority ?? "UNKNOWN"}</dd>
          <dt>Al-sat kotasyonu kaybı (oran)</dt><dd>{item.round_trip_loss ?? "UNKNOWN"}</dd>
          <dt>Token-2022 risk işaretleri</dt><dd>{item.risky_extensions.join(", ") || "—"}</dd>
          <dt>Bulgular</dt><dd>{item.reasons.join(", ") || "—"}</dd>
          <dt>Doğrulanamayan</dt><dd>{item.unverified.join(", ") || "—"}</dd>
        </dl>
      </details>)}
    </>}
  </article>;
}
