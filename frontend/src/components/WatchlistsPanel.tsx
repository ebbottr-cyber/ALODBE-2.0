import { useState, type FormEvent } from "react";
import type { InstrumentSelection } from "../api/types";
import { InstrumentBrowser, MARKET_NAMES } from "./InstrumentBrowser";

const KEY = "alodbe.watchlists.v1";
type Entry = InstrumentSelection & { note: string };
type List = { id: string; name: string; entries: Entry[] };

function loadLists(): List[] {
  try {
    const saved: unknown = JSON.parse(localStorage.getItem(KEY) ?? "null");
    if (Array.isArray(saved)) return saved.filter((item): item is List =>
      item != null && typeof item.id === "string" && typeof item.name === "string" &&
      Array.isArray(item.entries)).slice(0, 12).map(item => ({
        id: item.id, name: item.name.slice(0, 50),
        entries: item.entries.filter(entry => entry && typeof entry.symbol === "string" &&
          Object.hasOwn(MARKET_NAMES, entry.market_id) && entry.adapter_id === `v131_${entry.market_id}` &&
          ["1m", "5m", "15m", "1h", "4h", "1d"].includes(entry.timeframe) &&
          typeof entry.note === "string").slice(0, 100),
      }));
  } catch { /* Invalid or unavailable browser storage falls back to a blank list. */ }
  return [{ id: "favorites", name: "Favoriler", entries: [] }];
}

const keyOf = (entry: InstrumentSelection) => JSON.stringify([entry.market_id, entry.symbol, entry.timeframe]);

export function WatchlistsPanel({ open }: { open: (entry: InstrumentSelection) => void }) {
  const [lists, setLists] = useState(loadLists);
  const [selected, setSelected] = useState(lists[0]?.id ?? "");
  const [name, setName] = useState("");
  const [error, setError] = useState<string>();
  const list = lists.find(item => item.id === selected);

  function save(next: List[]) {
    setLists(next);
    try {
      localStorage.setItem(KEY, JSON.stringify(next));
      setError(undefined);
    } catch {
      setError("Tarayıcı kaydı kullanılamıyor. Değişiklikler bu oturumda geçerli.");
    }
  }

  function addList(event: FormEvent) {
    event.preventDefault();
    if (!name.trim() || lists.length >= 12) return;
    const id = crypto.randomUUID();
    save([...lists, { id, name: name.trim(), entries: [] }]);
    setSelected(id);
    setName("");
  }

  function update(entries: Entry[]) {
    if (list) save(lists.map(item => item.id === selected ? { ...list, entries } : item));
  }

  return <section className="card">
    <h2>İzleme Listeleri</h2>
    <p className="hint">Listeler ve sembol notları bu tarayıcıda saklanır.</p>
    {error && <p role="alert" className="error">{error}</p>}
    <form className="form-row" onSubmit={addList}>
      <label>Liste adı <input required maxLength={50} value={name} onChange={event => setName(event.target.value)} /></label>
      <button type="submit" disabled={lists.length >= 12}>Liste oluştur</button>
    </form>
    {list && <>
      <label>İzleme listesi <select value={selected} onChange={event => setSelected(event.target.value)}>
        {lists.map(item => <option key={item.id} value={item.id}>{item.name} ({item.entries.length})</option>)}
      </select></label>
      <details open={list.entries.length === 0}>
        <summary>Sembol ekle</summary>
        <InstrumentBrowser select={instrument => {
          if (list.entries.length >= 100) {
            setError("Bu liste 100 kayıt sınırına ulaştı.");
          } else if (!list.entries.some(item => keyOf(item) === keyOf(instrument))) {
            update([...list.entries, { ...instrument, note: "" }]);
          }
        }} />
      </details>
      {list.entries.length === 0 && <p>Bu listede sembol yok.</p>}
      <ul className="plain">{list.entries.map(entry => <li className="form-row" key={keyOf(entry)}>
        <button type="button" className="secondary-button" onClick={() => open(entry)}>{entry.market_id} · {entry.symbol} · {entry.timeframe}</button>
        <label>Sembol notu <input key={selected} defaultValue={entry.note} maxLength={280} onBlur={event => {
          const note = event.target.value.trim();
          if (entry.note !== note) update(list.entries.map(item =>
            keyOf(item) === keyOf(entry) ? { ...entry, note } : item));
        }} /></label>
        <button type="button" className="secondary-button" onClick={() =>
          update(list.entries.filter(item => keyOf(item) !== keyOf(entry)))}>Listeden çıkar</button>
      </li>)}</ul>
    </>}
  </section>;
}
