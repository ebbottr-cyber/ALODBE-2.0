import { useEffect, useState, type FormEvent } from "react";
import { api } from "../api/client";
import type { InstrumentPage, InstrumentSelection } from "../api/types";

export const MARKET_NAMES = {
  bist: "BIST", nasdaq: "NASDAQ", nyse: "NYSE", xetra: "XETRA",
  binance_futures: "Binance Futures USDM", bealod_solana: "BEALOD Solana",
};
export type MarketId = keyof typeof MARKET_NAMES;

export function InstrumentBrowser({ select, initialMarket = "bist" }: {
  select: (instrument: InstrumentSelection) => void;
  initialMarket?: MarketId;
}) {
  const [market, setMarket] = useState(initialMarket);
  const [prefix, setPrefix] = useState("");
  const [query, setQuery] = useState<{ market: MarketId; prefix: string; after: string }>();
  const [page, setPage] = useState<InstrumentPage>();
  const [error, setError] = useState<string>();
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!query) return;
    const controller = new AbortController();
    setPage(undefined);
    setError(undefined);
    setLoading(true);
    void api.instruments(query.market, query.prefix, query.after, controller.signal).then(
      (response) => {
        if (!controller.signal.aborted) setPage(response);
      },
      (reason: unknown) => {
        if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : String(reason));
      },
    ).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [query]);

  function search(event: FormEvent) {
    event.preventDefault();
    setQuery({ market, prefix: prefix.trim(), after: "" });
  }

  return <div>
    <form className="form-row" onSubmit={search}>
      <label>Piyasa
        <select value={market} onChange={(event) => {
          setMarket(event.target.value as MarketId);
          setQuery(undefined);
          setPage(undefined);
          setError(undefined);
          setLoading(false);
        }}>
          {Object.entries(MARKET_NAMES).map(([id, name]) => <option value={id} key={id}>{name}</option>)}
        </select>
      </label>
      <label>Sembol veya kimlik <input value={prefix} maxLength={200} onChange={(event) => setPrefix(event.target.value)} /></label>
      <button type="submit">Sembol ara</button>
    </form>
    {loading && <p role="status">Yükleniyor…</p>}
    {error && <p role="alert" className="error">{error}</p>}
    {page?.status === "UNAVAILABLE" && <p className="hint">V131 sembol kataloğu bu piyasa için kullanılamıyor.</p>}
    {page?.status === "HISTORICAL" && <>
      <p className="hint">{MARKET_NAMES[market]} · {page.adapter_id} · {page.currency} · HISTORICAL</p>
      {page.items.length === 0 && <p>Aramayla eşleşen sembol yok.</p>}
      <ul className="plain instrument-results">{page.items.map(({ symbol, timeframes }) => (
        <li key={symbol}>
          <strong>{symbol}</strong>
          {timeframes.map((timeframe) => <button key={timeframe} type="button" className="secondary-button"
            onClick={() => page.adapter_id && select({ market_id: page.market_id, adapter_id: page.adapter_id, symbol, timeframe })}>
            {timeframe}
          </button>)}
        </li>
      ))}</ul>
      {query?.after && <button type="button" className="secondary-button" onClick={() => setQuery({ ...query, after: "" })}>İlk sayfa</button>}
      {query && page.next_cursor && <button type="button" className="secondary-button"
        onClick={() => setQuery({ ...query, after: page.next_cursor ?? "" })}>Sonraki sayfa</button>}
    </>}
  </div>;
}
