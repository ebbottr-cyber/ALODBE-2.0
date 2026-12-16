import { useState, type FormEvent } from "react";
import { api } from "../api/client";
import type { PaperFillPage } from "../api/types";
import { useApi } from "../api/useApi";

const MARKETS = ["binance_futures", "bealod_solana", "bist", "nasdaq", "nyse", "xetra"];

export function PaperPanel() {
  const { data, error, reload } = useApi(api.accounts);
  const [selected, setSelected] = useState<number>();
  const [form, setForm] = useState({ name: "", market_id: "nasdaq", initial_cash: "", fee_bps: "0" });
  const [msg, setMsg] = useState<string | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setMsg(null);
    try {
      await api.createAccount(form);
      setForm({ ...form, name: "", initial_cash: "" });
      reload();
    } catch (err) {
      setMsg(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <section>
      <form className="card form" onSubmit={submit}>
        <h3>Yeni paper hesap</h3>
        <p className="hint">Başlangıç bakiyesini sen belirlersin; sistem bakiye üretmez.</p>
        <label>Ad<input required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
        <label>Piyasa
          <select value={form.market_id} onChange={(e) => setForm({ ...form, market_id: e.target.value })}>
            {MARKETS.map((m) => <option key={m}>{m}</option>)}
          </select>
        </label>
        <label>Başlangıç bakiyesi<input required inputMode="decimal" value={form.initial_cash} onChange={(e) => setForm({ ...form, initial_cash: e.target.value })} /></label>
        <label>Komisyon (bps)<input inputMode="decimal" value={form.fee_bps} onChange={(e) => setForm({ ...form, fee_bps: e.target.value })} /></label>
        <button type="submit">Oluştur</button>
        {msg && <p className="error">{msg}</p>}
      </form>
      <div className="card scroll">
        <h3>Hesaplar</h3>
        {error && <p className="error">{error}</p>}
        {data && data.length === 0 && <p>Henüz paper hesap yok.</p>}
        {data && data.length > 0 && (
          <table>
            <thead><tr><th>#</th><th>Ad</th><th>Piyasa</th><th>Nakit</th><th>Özsermaye*</th><th>Açık poz.</th><th>Geçmiş</th></tr></thead>
            <tbody>
              {data.map((a) => (
                <tr key={a.id}>
                  <td>{a.id}</td><td>{a.name}</td><td>{a.market_id}</td>
                  <td>{a.cash} {a.currency}</td><td>{a.equity} {a.currency}</td><td>{a.open_positions}</td>
                  <td><button className="secondary-button" type="button" onClick={() => setSelected(a.id)}>Dolumlar · #{a.id}</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <p className="hint">* Özsermaye son dolum fiyatıyla değerlenir (canlı fiyat beslemesi henüz yok).</p>
      </div>
      {selected !== undefined && <PaperFills accountId={selected} key={selected} />}
    </section>
  );
}


function PaperFills({ accountId }: { accountId: number }) {
  const [cursor, setCursor] = useState<PaperFillPage["next_cursor"]>(null);
  return <PaperFillRows accountId={accountId} cursor={cursor} select={setCursor}
    key={JSON.stringify(cursor)} />;
}

function PaperFillRows({ accountId, cursor, select }: {
  accountId: number;
  cursor: PaperFillPage["next_cursor"];
  select: (cursor: PaperFillPage["next_cursor"]) => void;
}) {
  const { data, loading, error } = useApi(() => api.fills(accountId, cursor));
  return <article className="card">
    <h3>Paper defteri · #{accountId}</h3>
    {loading && <p role="status">Yükleniyor…</p>}
    {error && <p role="alert" className="error">{error}</p>}
    {data && <>
      <p className="hint">{data.mode} · {data.market_id} · {data.currency}</p>
      {!data.items.length && <p>0 dolum</p>}
      {data.items.length > 0 && <div className="scroll"><table>
        <thead><tr><th>Zaman</th><th>Sembol</th><th>Yön</th><th>Miktar</th>
          <th>Fiyat</th><th>Komisyon</th><th>Gerçekleşen K/Z</th><th>Kaynak</th></tr></thead>
        <tbody>{data.items.map(row => <tr key={row.id}>
          <td>{row.filled_at}</td><td>{row.symbol}</td><td>{row.side}</td><td>{row.quantity}</td>
          <td>{row.price}</td><td>{row.fee}</td><td>{row.realized_pnl}</td><td>{row.price_source}</td>
        </tr>)}</tbody>
      </table></div>}
      {cursor && <button type="button" className="secondary-button" onClick={() => select(null)}>İlk sayfa</button>}
      {data.next_cursor && <button type="button" className="secondary-button" onClick={() => select(data.next_cursor)}>Sonraki sayfa</button>}
    </>}
  </article>;
}
