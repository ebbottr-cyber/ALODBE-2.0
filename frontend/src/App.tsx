import { useEffect, useState, type FormEvent } from "react";
import { authenticate, clearAccessToken } from "./api/client";
import { AIPanel } from "./components/AIPanel";
import { DataCenterPanel } from "./components/DataCenterPanel";
import { EquityResearchPanel } from "./components/EquityResearchPanel";
import { MarketsPanel } from "./components/MarketsPanel";
import { OfficePanel } from "./components/OfficePanel";
import { PaperPanel } from "./components/PaperPanel";
import { RiskPanel } from "./components/RiskPanel";
import { SystemPanel } from "./components/SystemPanel";

const TABS = [
  { id: "system", label: "Sistem", el: <SystemPanel /> },
  { id: "markets", label: "Piyasalar", el: <MarketsPanel /> },
  { id: "risk", label: "Risk", el: <RiskPanel /> },
  { id: "paper", label: "Paper", el: <PaperPanel /> },
  { id: "data", label: "Veri Merkezi", el: <DataCenterPanel /> },
  { id: "equity", label: "Hisse Araştırma", el: <EquityResearchPanel /> },
  { id: "ai", label: "AI Academy", el: <AIPanel /> },
  { id: "office", label: "AI Office", el: <OfficePanel /> },
] as const;

export default function App() {
  const [tab, setTab] = useState<(typeof TABS)[number]["id"]>("system");
  const [authenticated, setAuthenticated] = useState(false);
  const [token, setToken] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  function logout() {
    clearAccessToken();
    setAuthenticated(false);
    setToken("");
    setTab("system");
  }

  useEffect(() => {
    const expired = () => {
      logout();
      setError("Oturum sona erdi. Yeniden giriş yap.");
    };
    window.addEventListener("alodbe-auth-expired", expired);
    return () => {
      window.removeEventListener("alodbe-auth-expired", expired);
      clearAccessToken();
    };
  }, []);

  async function login(e: FormEvent) {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await authenticate(token.trim());
      setAuthenticated(true);
      setToken("");
    } catch (err) {
      clearAccessToken();
      setError(err instanceof Error ? err.message : "Giriş doğrulanamadı.");
    } finally {
      setBusy(false);
    }
  }

  if (!authenticated) {
    return (
      <div className="app">
        <header>
          <h1>ALODBE <span>2.0</span></h1>
          <span className="badge warn">PAPER TRADING</span>
        </header>
        <form className="card form" onSubmit={login}>
          <h3>Güvenli operatör girişi</h3>
          <p className="hint">Erişim anahtarı yalnızca bu oturumun belleğinde tutulur.</p>
          <label>Erişim anahtarı
            <input type="password" autoComplete="off" required value={token}
              onChange={(e) => setToken(e.target.value)} disabled={busy} />
          </label>
          <button type="submit" disabled={busy}>Giriş yap</button>
          {error && <p role="alert" className="error">{error}</p>}
        </form>
      </div>
    );
  }
  const current = TABS.find((t) => t.id === tab)!;
  return (
    <div className="app">
      <header>
        <h1>ALODBE <span>2.0</span></h1>
        <span className="badge warn" title="Gerçek emir gönderimi devre dışı">PAPER TRADING</span>
      </header>
      <button type="button" onClick={logout}>Çıkış yap</button>
      <nav role="tablist">
        {TABS.map((t) => (
          <button key={t.id} role="tab" aria-selected={t.id === tab} onClick={() => setTab(t.id)}>
            {t.label}
          </button>
        ))}
      </nav>
      <main>{current.el}</main>
    </div>
  );
}
