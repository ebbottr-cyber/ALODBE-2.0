import { useState, type FormEvent } from "react";
import { api } from "../api/client";
import type { DcfResult } from "../api/types";

function decimalRate(raw: string) {
  const value = Number(raw);
  return (value / 100).toFixed(6);
}

const formatMoney = new Intl.NumberFormat("tr-TR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

export function ValuationPanel() {
  const [result, setResult] = useState<DcfResult>();
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);

  async function calculate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const values = new FormData(event.currentTarget);
    const get = (key: string) => String(values.get(key) ?? "");
    setBusy(true);
    setError(undefined);
    setResult(undefined);
    try {
      setResult(await api.dcf({
        currency: get("currency"),
        base_free_cash_flow: get("cash"),
        annual_growth: decimalRate(get("growth")),
        discount_rate: decimalRate(get("discount")),
        terminal_growth: decimalRate(get("terminal")),
        years: Number(get("years")),
        reference_enterprise_value: get("reference") || null,
      }));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  }

  return <section>
    <form className="card form" onSubmit={calculate}>
      <h2>Finansal Analiz</h2>
      <p className="hint">DCF ve Reverse DCF için bir şirketin doğruladığınız kaldıraçsız serbest nakit akışını ve aynı para birimindeki varsayımları girin. Şirket finansalları bu ekrana otomatik aktarılmıyor.</p>
      <label>Para birimi <select name="currency"><option>TRY</option><option>USD</option><option>EUR</option></select></label>
      <label>Baz yıl serbest nakit akışı <input name="cash" type="number" min="0.01" max="1000000000000000" step="any" required /></label>
      <label>Yıllık büyüme (%) <input name="growth" type="number" min="-95" max="200" step="any" required /></label>
      <label>İskonto oranı (%) <input name="discount" type="number" min="0.01" max="100" step="any" required /></label>
      <label>Terminal büyüme (%) <input name="terminal" type="number" min="-20" max="99.99" step="any" required /></label>
      <label>Tahmin süresi (yıl) <input name="years" type="number" min="1" max="15" step="1" required /></label>
      <label>Reverse DCF için referans firma değeri <input name="reference" type="number" min="0.01" max="1000000000000000" step="any" /></label>
      <button disabled={busy} type="submit">{busy ? "Hesaplanıyor…" : "Varsayımları hesapla"}</button>
      {error && <p role="alert" className="error">{error}</p>}
    </form>
    {result && <article className="card" aria-live="polite">
      <h3>Varsayımsal firma değeri</h3>
      <strong className="balance-value">{formatMoney.format(Number(result.enterprise_value))} {result.currency}</strong>
      <p className="hint">Kaynak operatör girdileri. Sonuç firma değeridir. Gordon terminal değeri ve girilen iskonto oranı kullanıldı.</p>
      {result.reference_enterprise_value && <p>Referans değerin ima ettiği yıllık büyüme {result.implied_annual_growth == null
        ? "UNAVAILABLE · Hesaplama aralığı dışında" : `% ${Number(result.implied_annual_growth) * 100}`}</p>}
      <div className="scroll"><table>
        <caption>İskonto ve terminal büyüme duyarlılığı</caption>
        <thead><tr><th>İskonto %</th><th>Terminal büyüme %</th><th>Firma değeri ({result.currency})</th></tr></thead>
        <tbody>{result.sensitivity.map(item => <tr key={`${item.discount_rate}/${item.terminal_growth}`}>
          <td>{(Number(item.discount_rate) * 100).toFixed(2)}</td>
          <td>{(Number(item.terminal_growth) * 100).toFixed(2)}</td>
          <td>{item.enterprise_value === null ? "UNAVAILABLE" : formatMoney.format(Number(item.enterprise_value))}</td>
        </tr>)}</tbody>
      </table></div>
    </article>}
  </section>;
}
