import { useEffect, useState, type FormEvent } from "react";
import { api } from "../api/client";
import type { AutoWorkerDetail, ChartData, DataSourceStatus, InstrumentSelection } from "../api/types";
import { useApi } from "../api/useApi";
import { PriceChart, type TradeMarker } from "./PriceChart";

const TIMEFRAMES = ["1m", "5m", "15m", "1h", "4h", "1d"];

export function MarketPriceChart({ marketId, instrument, sources, trades }: {
  marketId: string;
  instrument?: InstrumentSelection;
  sources: DataSourceStatus[];
  trades: AutoWorkerDetail["trades"];
}) {
  const available = useApi(() => api.chartSeries(marketId));
  const [selected, setSelected] = useState<InstrumentSelection>();
  const [retry, setRetry] = useState(0);
  const sourceItems = available.data?.items ?? [];
  const selection = selected ?? instrument ?? sourceItems[0];
  const selectedKey = selection ? JSON.stringify(selection) : "";
  const [chart, setChart] = useState<ChartData>();
  const [error, setError] = useState<string>();
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!selectedKey) return;
    const query = JSON.parse(selectedKey) as InstrumentSelection;
    const controller = new AbortController();
    setLoading(true);
    setChart(undefined);
    setError(undefined);
    void api.chart(query, controller.signal).then((response) => {
      if (!controller.signal.aborted) setChart(response);
    }, (reason: unknown) => {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : String(reason));
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [selectedKey, retry]);

  const displayed = chart && selection && chart.market_id === selection.market_id &&
    chart.symbol === selection.symbol && chart.adapter_id === selection.adapter_id &&
    chart.timeframe === selection.timeframe ? chart : undefined;
  const markers: TradeMarker[] = displayed ? trades
    .filter(trade => trade.symbol === displayed.symbol)
    .flatMap(trade => [
      { at: trade.entry_observed_at ?? trade.opened_at, side: "entry" as const, price: Number(trade.entry_price) },
      ...(trade.closed_at && trade.exit_price
        ? [{ at: trade.exit_observed_at ?? trade.closed_at, side: "exit" as const, price: Number(trade.exit_price) }]
        : []),
    ]) : [];

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const adapter_id = String(fields.get("source") ?? "");
    const symbol = String(fields.get("symbol") ?? "").trim();
    const timeframe = String(fields.get("timeframe") ?? "");
    if (symbol && adapter_id && TIMEFRAMES.includes(timeframe)) {
      setSelected({ market_id: marketId, adapter_id, symbol, timeframe });
      setRetry(count => count + 1);
    }
  }

  const sourceIds = [...new Set([...sourceItems.map(row => row.adapter_id), ...sources.map(row => row.id)])];
  return <article className="card market-chart" aria-label="Piyasa fiyat grafiği">
    <div className="terminal-card-head">
      <h3>Fiyat grafiği</h3>
      {selection && <span className="badge muted">{selection.symbol} · {selection.timeframe}</span>}
    </div>
    {sourceItems.length > 0 && <label>Kayıtlı grafik serisi
      <select value={sourceItems.some(row => JSON.stringify(row) === selectedKey) ? selectedKey : ""}
        onChange={(event) => setSelected(sourceItems.find(row => JSON.stringify(row) === event.target.value))}>
        <option value="" disabled>Seri seç</option>
        {sourceItems.map(row => <option key={JSON.stringify(row)} value={JSON.stringify(row)}>
          {row.symbol} · {row.timeframe} · {row.adapter_id}
        </option>)}
      </select>
    </label>}
    {(loading || (available.loading && !selection)) && <p role="status">Grafik verisi yükleniyor…</p>}
    {error && <p role="alert" className="error">Grafik alınamadı: {error}</p>}
    {!selection && !available.loading && <p className="hint">{available.error
      ? "Grafik kaynakları okunamadı."
      : "Bu piyasa için kayıtlı mum serisi bulunamadı."}</p>}
    {displayed && displayed.bars.length < 2 && <p className="hint">Seçilen seride grafik için yeterli mum bulunamadı.</p>}
    {displayed && displayed.bars.length >= 2 && <>
      <p className="hint">
        {displayed.attribution ?? displayed.adapter_id} · {displayed.currency ?? "—"} ·
        {" "}{displayed.timeframe} · Geçmiş veri · Son mum {displayed.last_bar_at ?? displayed.bars.at(-1)?.t ?? "—"}
        {displayed.bar_age_seconds != null && ` · Mum yaşı ${displayed.bar_age_seconds} sn`}
      </p>
      <PriceChart key={selectedKey} bars={displayed.bars} markers={markers} title={`${displayed.symbol} ${displayed.timeframe}`} />
    </>}
    {(!selection || error || displayed && displayed.bars.length < 2) &&
      <button type="button" className="secondary-button" disabled={available.loading || loading} onClick={() => {
        available.reload(); if (selection) setRetry(count => count + 1);
      }}>Grafik kaynaklarını yenile</button>}
    {sourceIds.length > 0 && <details className="market-details">
      <summary>Sembol ve zaman dilimi gir</summary>
      <form key={selectedKey} className="form-row" onSubmit={submit}>
        <label>Kaynak <select name="source" defaultValue={selection?.adapter_id ?? sourceIds[0]}>
          {sourceIds.map(source => <option key={source}>{source}</option>)}
        </select></label>
        <label>Sembol <input name="symbol" maxLength={200} required defaultValue={selection?.symbol ?? ""} /></label>
        <label>Zaman dilimi <select name="timeframe" defaultValue={selection?.timeframe ?? "1d"}>
          {TIMEFRAMES.map(timeframe => <option key={timeframe}>{timeframe}</option>)}
        </select></label>
        <button disabled={loading} type="submit">Grafiği yükle</button>
      </form>
    </details>}
  </article>;
}
