import { useState } from "react";
import { api } from "../api/client";
import { useApi } from "../api/useApi";

export function RiskPanel() {
  const { data, error, reload } = useApi(api.risk);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string>();
  if (error) return <p className="error">{error}</p>;
  if (!data) return <p>Yükleniyor…</p>;

  const toggle = async () => {
    setBusy(true);
    setActionError(undefined);
    try {
      await api.setKillSwitch(!data.kill_switch_active);
      reload();
    } catch (reason) {
      setActionError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section>
      <div className="card">
        <h3>ALODBE iç işlem kill switch</h3>
        <p>{data.kill_switch_active ? "AKTİF: ALODBE içindeki yeni paper emirleri engelleniyor." : "Pasif."}</p>
        <p className="hint">Kapsam ALODBE iç Paper defteri ve motorlarıdır. Dış ETRE worker kendi risk kontrollerini kullanır.</p>
        <button className={data.kill_switch_active ? "" : "danger"} onClick={toggle} disabled={busy}>
          {data.kill_switch_active ? "Kill switch'i kapat" : "Kill switch'i etkinleştir"}
        </button>
        {actionError && <p role="alert" className="error">{actionError}</p>}
      </div>
      <div className="card scroll">
        <h3>Piyasa limitleri</h3>
        <table>
          <thead>
            <tr><th>Piyasa</th><th>Emir maks.</th><th>Pozisyon maks.</th><th>Kaldıraç</th><th>Açık poz.</th><th>Günlük zarar</th><th>Short</th></tr>
          </thead>
          <tbody>
            {Object.entries(data.limits).map(([id, l]) => (
              <tr key={id}>
                <td>{id}</td><td>{l.max_order_notional}</td><td>{l.max_position_notional}</td>
                <td>{l.max_leverage}x</td><td>{l.max_open_positions}</td><td>{l.max_daily_loss}</td>
                <td>{l.allow_short ? "Evet" : "Hayır"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
