import { useState } from "react";
import { AIPanel } from "./components/AIPanel";
import { MarketsPanel } from "./components/MarketsPanel";
import { PaperPanel } from "./components/PaperPanel";
import { RiskPanel } from "./components/RiskPanel";
import { SystemPanel } from "./components/SystemPanel";

const TABS = [
  { id: "system", label: "Sistem", el: <SystemPanel /> },
  { id: "markets", label: "Piyasalar", el: <MarketsPanel /> },
  { id: "risk", label: "Risk", el: <RiskPanel /> },
  { id: "paper", label: "Paper", el: <PaperPanel /> },
  { id: "ai", label: "AI Academy", el: <AIPanel /> },
] as const;

export default function App() {
  const [tab, setTab] = useState<(typeof TABS)[number]["id"]>("system");
  const current = TABS.find((t) => t.id === tab)!;
  return (
    <div className="app">
      <header>
        <h1>ALODBE <span>2.0</span></h1>
        <span className="badge warn" title="Gerçek emir gönderimi devre dışı">PAPER TRADING</span>
      </header>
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
