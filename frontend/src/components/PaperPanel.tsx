import { useState, type FormEvent } from "react";
import { api } from "../api/client";
import { useApi } from "../api/useApi";

const MARKETS = ["binance_futures", "bealod_solana", "bist", "nasdaq", "nyse", "xetra"];

export function PaperPanel() {
  const { data, error, reload } = useApi(api.accounts);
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
            <thead><tr><th>#</th><th>Ad</th><th>Piyasa</th><th>Nakit</th><th>Özsermaye*</th><th>Açık poz.</th></tr></thead>
            <tbody>
              {data.map((a) => (
                <tr key={a.id}>
                  <td>{a.id}</td><td>{a.name}</td><td>{a.market_id}</td>
                  <td>{a.cash} {a.currency}</td><td>{a.equity} {a.currency}</td><td>{a.open_positions}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <p className="hint">* Özsermaye son dolum fiyatıyla değerlenir (canlı fiyat beslemesi henüz yok).</p>
      </div>
    </section>
  );
}
