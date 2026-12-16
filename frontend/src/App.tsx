import { lazy, Suspense, useEffect, useRef, useState, type FormEvent } from "react";
import { api, authenticate, clearAccessToken } from "./api/client";
import type { InstrumentSelection } from "./api/types";
import { useApi } from "./api/useApi";
import { InstrumentBrowser, MARKET_NAMES, type MarketId } from "./components/InstrumentBrowser";

const TerminalHome = lazy(() => import("./components/TerminalHome").then(m => ({ default: m.TerminalHome })));
const WatchlistsPanel = lazy(() => import("./components/WatchlistsPanel").then(m => ({ default: m.WatchlistsPanel })));
const ScreenerPanel = lazy(() => import("./components/ScreenerPanel").then(m => ({ default: m.ScreenerPanel })));
const MarketScreen = lazy(() => import("./components/MarketScreen").then(m => ({ default: m.MarketScreen })));
const panels = {
  equity: lazy(() => import("./components/EquityResearchPanel").then(m => ({ default: m.EquityResearchPanel }))),
  valuation: lazy(() => import("./components/ValuationPanel").then(m => ({ default: m.ValuationPanel }))),
  reports: lazy(() => import("./components/ReportsPanel").then(m => ({ default: m.ReportsPanel }))),
  news: lazy(() => import("./components/ResearchPanels").then(m => ({ default: m.NewsPanel }))),
  correlation: lazy(() => import("./components/ResearchPanels").then(m => ({ default: m.CrossAssetPanel }))),
  ai: lazy(() => import("./components/AIPanel").then(m => ({ default: m.AIPanel }))),
  models: lazy(() => import("./components/AIModelsPanel").then(m => ({ default: m.AIModelsPanel }))),
  replay: lazy(() => import("./components/ReplayPanel").then(m => ({ default: m.ReplayPanel }))),
  risk: lazy(() => import("./components/RiskPanel").then(m => ({ default: m.RiskPanel }))),
  data: lazy(() => import("./components/DataCenterPanel").then(m => ({ default: m.DataCenterPanel }))),
  system: lazy(() => import("./components/SystemPanel").then(m => ({ default: m.SystemPanel }))),
  markets: lazy(() => import("./components/MarketsPanel").then(m => ({ default: m.MarketsPanel }))),
  paper: lazy(() => import("./components/PaperPanel").then(m => ({ default: m.PaperPanel }))),
  office: lazy(() => import("./components/OfficePanel").then(m => ({ default: m.OfficePanel }))),
};

const GROUPS = [
  { tr: "Terminal", en: "Terminal", routes: [
    { id: "home", tr: "Ana Sayfa", en: "Home", short: "⌂" },
  ] },
  { tr: "Piyasalar", en: "Markets", routes: [
    { id: "bist", tr: MARKET_NAMES.bist, en: MARKET_NAMES.bist, short: "BI" },
    { id: "nasdaq", tr: MARKET_NAMES.nasdaq, en: MARKET_NAMES.nasdaq, short: "NQ" },
    { id: "nyse", tr: MARKET_NAMES.nyse, en: MARKET_NAMES.nyse, short: "NY" },
    { id: "xetra", tr: MARKET_NAMES.xetra, en: MARKET_NAMES.xetra, short: "XE" },
    { id: "binance_futures", tr: MARKET_NAMES.binance_futures, en: MARKET_NAMES.binance_futures, short: "BN" },
    { id: "bealod_solana", tr: MARKET_NAMES.bealod_solana, en: MARKET_NAMES.bealod_solana, short: "BE" },
  ] },
  { tr: "Araştırma", en: "Research", routes: [
    { id: "watchlists", tr: "İzleme Listeleri", en: "Watchlists", short: "İL" },
    { id: "equity", tr: "Hisse Tarayıcı", en: "Equity Research", short: "EQ" },
    { id: "radar", tr: "Opportunity Radar", en: "Opportunity Radar", short: "OR" },
    { id: "valuation", tr: "Finansal Analiz", en: "Valuation", short: "DCF" },
    { id: "news", tr: "Haber Merkezi", en: "News", short: "HN" },
    { id: "reports", tr: "Araştırma Raporları", en: "Research Reports", short: "AR" },
    { id: "correlation", tr: "Varlıklar Arası Korelasyon", en: "Cross-Asset Correlation", short: "↔" },
    { id: "models", tr: "AI Modelleri", en: "AI Models", short: "AI" },
    { id: "ai", tr: "Merkezi Akademi", en: "Academy", short: "AK" },
    { id: "replay", tr: "Replay ve Backtest", en: "Replay and Backtest", short: "RP" },
  ] },
  { tr: "Portföy ve Sistem", en: "Portfolio and System", routes: [
    { id: "paper", tr: "Paper", en: "Paper Portfolio", short: "PF" },
    { id: "risk", tr: "Risk Yönetimi", en: "Risk", short: "RK" },
    { id: "data", tr: "Veri Kaynakları", en: "Data Center", short: "VR" },
    { id: "system", tr: "Sistem Sağlığı", en: "System Health", short: "SS" },
    { id: "markets", tr: "Ayarlar", en: "Settings", short: "⚙" },
    { id: "office", tr: "AI Office", en: "AI Office", short: "OF" },
  ] },
] as const;
const ROUTES = GROUPS.flatMap(group => [...group.routes]);

export type TabId = "home" | "radar" | "watchlists" | MarketId | keyof typeof panels;
type Language = "tr" | "en";

function isMarket(id: string): id is MarketId {
  return Object.hasOwn(MARKET_NAMES, id);
}

function locationTab(): TabId {
  const id = window.location.hash.slice(2).split("?")[0];
  return ROUTES.find(route => route.id === id)?.id ?? "home";
}

function routeInstrument(tab: TabId): InstrumentSelection | undefined {
  if (!isMarket(tab)) return;
  const params = new URLSearchParams(window.location.hash.split("?")[1]);
  const symbol = params.get("symbol");
  const timeframe = params.get("timeframe");
  if (symbol && symbol.length <= 200 && timeframe && ["1m", "5m", "15m", "1h", "4h", "1d"].includes(timeframe)) {
    return { market_id: tab, adapter_id: `v131_${tab}`, symbol, timeframe };
  }
}

function stored(key: string) {
  try { return localStorage.getItem(key); } catch { return null; }
}

function MarketHealth({ market }: { market: MarketId }) {
  const { data, error } = useApi(() => api.market(market), 60_000);
  if (error) return <span className="hint">UNAVAILABLE</span>;
  if (!data) return <span className="hint">…</span>;
  return <span className="hint" title={data.timezone}>
    {data.is_24_7 || data.session_open_now ? "OPEN" : "CLOSED"} · {data.state.toUpperCase()}
  </span>;
}

export default function App() {
  const [tab, setTab] = useState<TabId>(locationTab);
  const [instrument, setInstrument] = useState(() => routeInstrument(locationTab()));
  const [collapsed, setCollapsed] = useState(false);
  const [theme, setTheme] = useState(stored("alodbe.theme") === "light" ? "light" : "dark");
  const [language, setLanguage] = useState<Language>(stored("alodbe.language") === "en" ? "en" : "tr");
  const [online, setOnline] = useState(navigator.onLine);
  const [command, setCommand] = useState("");
  const dialog = useRef<HTMLDialogElement>(null);
  const tr = language === "tr";

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    document.documentElement.lang = language;
    try {
      localStorage.setItem("alodbe.theme", theme);
      localStorage.setItem("alodbe.language", language);
    } catch { /* Preferences still apply for this session. */ }
  }, [language, theme]);

  useEffect(() => {
    const locate = () => {
      const route = locationTab();
      setTab(route);
      setInstrument(routeInstrument(route));
      setMenuOpen(false);
    };
    const updateNetwork = () => setOnline(navigator.onLine);
    window.addEventListener("hashchange", locate);
    window.addEventListener("online", updateNetwork);
    window.addEventListener("offline", updateNetwork);
    return () => {
      window.removeEventListener("hashchange", locate);
      window.removeEventListener("online", updateNetwork);
      window.removeEventListener("offline", updateNetwork);
    };
  }, []);

  const [menuOpen, setMenuOpen] = useState(false);
  const [authenticated, setAuthenticated] = useState(false);
  const [token, setToken] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!authenticated) return;
    const onKey = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        if (!dialog.current?.open) dialog.current?.showModal();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [authenticated]);


  function logout() {
    clearAccessToken();
    setAuthenticated(false);
    setToken("");
    setTab("home");
    setInstrument(undefined);
    window.history.replaceState(null, "", "#/home");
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
          <h1>ALODBE <span>2.0</span><small>Financial Intelligence Terminal</small></h1>
          <span className="badge warn">PAPER TRADING</span>
        </header>
        {!online && <p role="status">OFFLINE · Bağlantı yok</p>}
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
  function navigate(next: TabId, selection?: InstrumentSelection) {
    const params = selection ? `?${new URLSearchParams({ symbol: selection.symbol, timeframe: selection.timeframe })}` : "";
    const hash = `#/${next}${params}`;
    if (window.location.hash !== hash) window.history.pushState(null, "", hash);
    setTab(next);
    setInstrument(selection);
    setMenuOpen(false);
    if (dialog.current?.open) dialog.current.close();
  }
  const Panel = tab === "home" || tab === "radar" || tab === "watchlists" || isMarket(tab) ? null : panels[tab];
  return (
    <div className="app terminal-shell">
      <header className="terminal-header">
        <div className="terminal-brand">
          <button type="button" className="menu-toggle secondary-button" aria-label="Menüyü aç veya kapat"
            aria-controls="terminal-nav" aria-expanded={menuOpen} onClick={() => setMenuOpen((open) => !open)}>{menuOpen ? "✕" : "☰"}</button>
          <button type="button" className="collapse-nav secondary-button" aria-label={tr ? "Kenar menüsünü daralt" : "Collapse navigation"}
            aria-controls="terminal-nav" aria-expanded={!collapsed} onClick={() => setCollapsed(value => !value)}>☰</button>
          <h1>ALODBE <span>2.0</span><small>Financial Intelligence Terminal</small></h1>
        </div>
        <div className="terminal-actions">
          <button type="button" className="secondary-button" onClick={() => dialog.current?.showModal()}>{tr ? "Ara" : "Search"} <kbd>Ctrl K</kbd></button>
          <button type="button" className="secondary-button toolbar-theme" onClick={() => setTheme(value => value === "dark" ? "light" : "dark")}
            aria-label={tr ? "Temayı değiştir" : "Switch theme"}>{theme === "dark" ? "☀" : "☾"}</button>
          <button type="button" className="secondary-button toolbar-language" onClick={() => setLanguage(tr ? "en" : "tr")}
            aria-label={tr ? "English menu" : "Türkçe menü"}>{tr ? "EN" : "TR"}</button>
          <button type="button" className="secondary-button" onClick={logout}>{tr ? "Çıkış yap" : "Sign out"}</button>
        </div>
      </header>
      <div className="workspace-bar">
        <label>{tr ? "Piyasa" : "Market"} <select aria-label={tr ? "Piyasa seçici" : "Market selector"} value={isMarket(tab) ? tab : ""} onChange={event => {
          if (isMarket(event.target.value)) navigate(event.target.value);
        }}>
          <option value="" disabled>{tr ? "Piyasa seç" : "Select market"}</option>
          {Object.entries(MARKET_NAMES).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
        </select></label>
        {isMarket(tab) && <MarketHealth key={tab} market={tab} />}
        <span className="badge warn" title="Gerçek emir gönderimi devre dışı">PAPER / RESEARCH</span>
        {!online && <span role="status" className="badge warn">OFFLINE</span>}
      </div>
      <div className={collapsed ? "terminal-layout collapsed" : "terminal-layout"}>
        <nav id="terminal-nav" className={menuOpen ? "terminal-nav menu-open" : "terminal-nav"} role="tablist" aria-label="Terminal menüsü">
          {GROUPS.map(group => <div className="nav-group" key={group.en}>
            <p>{group[language]}</p>
            {group.routes.map(route => <button key={route.id} type="button" role="tab" title={route[language]}
              aria-label={route[language]} aria-selected={route.id === tab} onClick={() => navigate(route.id)}>
              <span className="nav-short" aria-hidden="true">{route.short}</span><span className="nav-label">{route[language]}</span>
            </button>)}
          </div>)}
        </nav>
        <main className="terminal-main">
          <Suspense fallback={<p role="status">{tr ? "Yükleniyor…" : "Loading…"}</p>}>
            {tab === "home" && <TerminalHome navigate={navigate} />}
            {isMarket(tab) && <MarketScreen key={JSON.stringify([tab, instrument])} marketId={tab} instrument={instrument} />}
            {tab === "radar" && <ScreenerPanel select={selection => {
              if (isMarket(selection.market_id)) navigate(selection.market_id, selection);
            }} />}
            {tab === "watchlists" && <WatchlistsPanel open={selection => {
              if (isMarket(selection.market_id)) navigate(selection.market_id, selection);
            }} />}
            {Panel && <Panel />}
          </Suspense>
        </main>
      </div>
      <dialog ref={dialog} className="terminal-command" aria-labelledby="command-title" onClose={() => setCommand("")}>
        <div className="terminal-card-head">
          <h2 id="command-title">{tr ? "Terminal arama" : "Terminal search"}</h2>
          <button type="button" className="secondary-button" onClick={() => dialog.current?.close()}>{tr ? "Kapat" : "Close"}</button>
        </div>
        <div className="command-preferences">
          <button type="button" className="secondary-button" onClick={() => setTheme(value => value === "dark" ? "light" : "dark")}>
            {tr ? "Temayı değiştir" : "Switch theme"}
          </button>
          <button type="button" className="secondary-button" onClick={() => setLanguage(tr ? "en" : "tr")}>
            {tr ? "English menu" : "Türkçe menü"}
          </button>
        </div>
        <label>{tr ? "Ekran adı" : "Screen name"} <input type="search" value={command} onChange={event => setCommand(event.target.value)} /></label>
        {command.trim() && <ul className="plain command-links">{ROUTES
          .filter(route => route[language].toLowerCase().includes(command.trim().toLowerCase()))
          .map(route => <li key={route.id}><button type="button" className="secondary-button" onClick={() => navigate(route.id)}>{route[language]}</button></li>)}</ul>}
        <hr />
        <InstrumentBrowser key={tab} initialMarket={isMarket(tab) ? tab : "bist"}
          select={selection => { if (isMarket(selection.market_id)) navigate(selection.market_id, selection); }} />
      </dialog>
    </div>
  );
}
