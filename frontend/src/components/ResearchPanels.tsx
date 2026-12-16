import { useState } from "react";
import { api } from "../api/client";
import type { CrossAssetResult, InstrumentSelection } from "../api/types";
import { useApi } from "../api/useApi";
import { InstrumentBrowser } from "./InstrumentBrowser";

export function NewsPanel() {
  const { data, error, loading } = useApi(api.news, 60_000);
  return <section className="card">
    <h2>Haber Merkezi</h2>
    {loading && !data && <p role="status">Yükleniyor…</p>}
    {error && <p role="alert" className="error">{error}</p>}
    {data && !error && <>
      <p className="hint">{data.source ?? "UNAVAILABLE"} · {data.status} · Kaynak zamanı {data.updated_at ?? "—"}</p>
      {data.items.length === 0 && <p>Gösterilebilen haber yok.</p>}
      <ul className="plain">{data.items.map((item) => <li key={item.url}>
        <a href={item.url} rel="noopener noreferrer" target="_blank">{item.title}</a>
        <p className="hint">{item.publisher} · Yayın {new Date(item.published_at).toLocaleString("tr-TR")}</p>
      </li>)}</ul>
    </>}
  </section>;
}

export function CrossAssetPanel() {
  const [lag, setLag] = useState(0);
  const [pair, setPair] = useState<InstrumentSelection[]>([]);
  const [result, setResult] = useState<CrossAssetResult>();
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);

  function select(instrument: InstrumentSelection) {
    if (busy) return;
    if (instrument.timeframe !== "1d") {
      setError("Karşılaştırma için iki günlük (1d) seri seçin.");
      return;
    }
    setResult(undefined);
    setError(undefined);
    setPair((current) => current.length === 2 ? [instrument] : [...current, instrument]);
  }

  async function compare() {
    if (busy || pair.length !== 2) return;
    setBusy(true);
    setError(undefined);
    setResult(undefined);
    try {
      setResult(await api.crossAsset(pair[0], pair[1], lag));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  return <section className="card">
    <h2>Varlıklar Arası Korelasyon</h2>
    <p className="hint">Pearson, kapanıştan kapanışa günlük getiriler üzerinde hesaplanır. İki seride başlangıç ve bitiş zamanları eşleşmelidir. En az 30 eşleşen getiri gerekir. Gecikme eşleşen gözlem adımıdır. Pozitif değer ilk varlığı ikinci varlıktan önceye kaydırır. Sonuç keşifseldir. Anlamlılık testi ve nedensellik çıkarımı yapılmaz.</p>
    <InstrumentBrowser select={select} />
    <ol>{pair.map((item, index) => <li key={index}>{item.market_id} · {item.symbol} · {item.adapter_id}</li>)}</ol>
    <label>Gecikme
      <select disabled={busy} value={lag} onChange={event => {
        setLag(Number(event.target.value)); setResult(undefined); setError(undefined);
      }}>
        {Array.from({ length: 11 }, (_, index) => index - 5).map(value =>
          <option key={value} value={value}>{value}</option>)}
      </select>
    </label>
    <button disabled={busy || pair.length !== 2} onClick={compare}>Korelasyonu hesapla</button>
    {busy && <p role="status">Hesaplanıyor…</p>}
    {error && <p role="alert" className="error">{error}</p>}
    {result && <dl>
      <dt>Durum</dt><dd>{result.status}</dd>
      <dt>Korelasyon</dt><dd>{result.correlation?.toFixed(3) ?? "—"}</dd>
      <dt>Beta (ilk / ikinci)</dt><dd>{result.beta_a_vs_b == null ? "—" : Number(result.beta_a_vs_b).toFixed(3)}</dd>
      <dt>Gecikme</dt><dd>{result.lag_observations}</dd>
      <dt>Ortak gözlem</dt><dd>{result.observations}</dd>
      <dt>Hesaplama zamanı</dt><dd>{result.observed_at}</dd>
      {result.reason && <><dt>Neden</dt><dd>{result.reason}</dd></>}
    </dl>}
  </section>;
}
