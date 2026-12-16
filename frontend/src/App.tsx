import { useEffect, useState, type FormEvent } from "react";
import { authenticate, clearAccessToken } from "./api/client";
import { AIModelsPanel } from "./components/AIModelsPanel";
import { AIPanel } from "./components/AIPanel";
import { DataCenterPanel } from "./components/DataCenterPanel";
import { EquityResearchPanel } from "./components/EquityResearchPanel";
import { MarketScreen } from "./components/MarketScreen";
import { MarketsPanel } from "./components/MarketsPanel";
import { OfficePanel } from "./components/OfficePanel";
import { PaperPanel } from "./components/PaperPanel";
import { ReplayPanel } from "./components/ReplayPanel";
import { RiskPanel } from "./components/RiskPanel";
import { SystemPanel } from "./components/SystemPanel";
import { TerminalHome } from "./components/TerminalHome";

const TABS = [
  { id: "home", label: "Dashboard", el: null },
  { id: "bealod_solana", label: "BEALOD Solana", el: <MarketScreen marketId="bealod_solana" /> },
  { id: "binance_futures", label: "Binance Futures", el: <MarketScreen marketId="binance_futures" /> },
  { id: "bist", label: "BIST", el: <MarketScreen marketId="bist" /> },
  { id: "nasdaq", label: "NASDAQ", el: <MarketScreen marketId="nasdaq" /> },
  { id: "nyse", label: "NYSE", el: <MarketScreen marketId="nyse" /> },
  { id: "xetra", label: "XETRA", el: <MarketScreen marketId="xetra" /> },
  { id: "equity", label: "Hisse Tarayıcı", el: <EquityResearchPanel /> },
  { id: "ai", label: "Merkezi Akademi", el: <AIPanel /> },
  { id: "models", label: "AI Modelleri", el: <AIModelsPanel /> },
  { id: "replay", label: "Replay ve Backtest", el: <ReplayPanel /> },
  { id: "risk", label: "Risk Yönetimi", el: <RiskPanel /> },
  { id: "data", label: "Veri Kaynakları", el: <DataCenterPanel /> },
  { id: "system", label: "Sistem Sağlığı", el: <SystemPanel /> },
  { id: "markets", label: "Ayarlar", el: <MarketsPanel /> },
  { id: "paper", label: "Paper", el: <PaperPanel /> },
  { id: "office", label: "AI Office", el: <OfficePanel /> },
] as const;

export type TabId = (typeof TABS)[number]["id"];

export default function App() {
  const [tab, setTab] = useState<(typeof TABS)[number]["id"]>("home");
  const [menuOpen, setMenuOpen] = useState(false);
  const [authenticated, setAuthenticated] = useState(false);
  const [token, setToken] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  function logout() {
    clearAccessToken();
    setAuthenticated(false);
    setToken("");
    setTab("home");
    setMenuOpen(false);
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

  useEffect(() => {
    if (!menuOpen) return;
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") setMenuOpen(false);
    };
    window.addEventListener("keydown", closeOnEscape);
    return () => window.removeEventListener("keydown", closeOnEscape);
  }, [menuOpen]);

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
  function navigate(next: (typeof TABS)[number]["id"]) {
    setTab(next);
    setMenuOpen(false);
  }
  return (
    <div className="app terminal-shell">
      <header className="terminal-header">
        <div className="terminal-brand">
          <button type="button" className="menu-toggle secondary-button" aria-label="Menüyü aç veya kapat" aria-controls="terminal-nav" aria-expanded={menuOpen} onClick={() => setMenuOpen((open) => !open)}>{menuOpen ? "✕" : "☰"}</button>
          <h1>ALODBE <span>2.0</span></h1>
        </div>
        <div className="terminal-actions">
          <span className="badge warn" title="Gerçek emir gönderimi devre dışı">PAPER TRADING</span>
          <button type="button" className="secondary-button" onClick={logout}>Çıkış yap</button>
        </div>
      </header>
      <div className="terminal-layout">
        <nav id="terminal-nav" className={menuOpen ? "terminal-nav menu-open" : "terminal-nav"} role="tablist" aria-label="Terminal menüsü">
          {TABS.map((t) => (
            <button key={t.id} role="tab" aria-selected={t.id === tab} onClick={() => navigate(t.id)}>
              {t.label}
            </button>
          ))}
        </nav>
        <main className="terminal-main">{tab === "home" ? <TerminalHome navigate={navigate} /> : current.el}</main>
      </div>
    </div>
  );
}
