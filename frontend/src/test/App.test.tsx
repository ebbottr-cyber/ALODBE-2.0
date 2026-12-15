import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import App from "../App";

const health = {
  status: "ok",
  foundation: "FOUNDATION V2.0.001",
  version: "2.0.1",
  time: "2026-12-15T00:00:00+00:00",
  uptime_seconds: 3,
  checks: { database: "ok", trading_mode_paper: "ok", live_trading_disabled: "ok" },
  trading_mode: "paper",
  live_trading_enabled: false,
  kill_switch_active: false,
  database: { ok: true, journal_mode: "wal", schema_version: 1 },
  markets: [],
  data_sources: [{ id: "csv", state: "not_configured", detail: "directory not found" }],
  ai_integrations: [],
  ai_integrations_ready: 0,
  ai_office: "not_connected",
  runtime: { python: "3.12", platform: "test", port: 8710 },
};

const integrations = [
  {
    id: "lightgbm", name: "LightGBM", role: "trees", status: "not_installed",
    package_installed: false, adapter_implemented: false,
    install_hint: "pip install -e .[ai-lightgbm]", capabilities: ["train"], license: "MIT", notes: [],
  },
];

function mockFetch(routes: Record<string, unknown>) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      const body = routes[url];
      if (body === undefined) return new Response(JSON.stringify({ detail: "nf" }), { status: 404 });
      return new Response(JSON.stringify(body), { status: 200 });
    }),
  );
}

describe("App", () => {
  beforeEach(() => vi.unstubAllGlobals());

  it("shows paper-only system health from the API", async () => {
    mockFetch({ "/api/health/detailed": health });
    render(<App />);
    expect(screen.getByText("PAPER TRADING")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText(/FOUNDATION V2.0.001/)).toBeInTheDocument());
    expect(screen.getByText(/gerçek emir yok/)).toBeInTheDocument();
    expect(screen.getAllByText("Bağlı değil").length).toBeGreaterThan(0);
  });

  it("shows backend errors instead of fake data", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("offline"); }));
    render(<App />);
    await waitFor(() => expect(screen.getByText(/Backend'e ulaşılamadı: offline/)).toBeInTheDocument());
  });

  it("lists AI integrations with honest status", async () => {
    mockFetch({ "/api/health/detailed": health, "/api/ai/integrations": integrations });
    render(<App />);
    fireEvent.click(screen.getByRole("tab", { name: "AI Academy" }));
    await waitFor(() => expect(screen.getByText("LightGBM")).toBeInTheDocument());
    expect(screen.getByText("Kurulu değil")).toBeInTheDocument();
    expect(screen.getByText(/0 tanesi kullanıma hazır/)).toBeInTheDocument();
  });

  it("shows an empty state when no paper accounts exist", async () => {
    mockFetch({ "/api/health/detailed": health, "/api/paper/accounts": [] });
    render(<App />);
    fireEvent.click(screen.getByRole("tab", { name: "Paper" }));
    await waitFor(() => expect(screen.getByText("Henüz paper hesap yok.")).toBeInTheDocument());
  });
});
