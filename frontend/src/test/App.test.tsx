import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import App from "../App";

const health = {
  status: "ok",
  foundation: "FOUNDATION V2.0.001",
  version: "2.0.23",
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
      if (url === "/api/auth/verify") return new Response(null, { status: 204 });
      const body = routes[url];
      if (body === undefined) return new Response(JSON.stringify({ detail: "nf" }), { status: 404 });
      return new Response(JSON.stringify(body), { status: 200 });
    }),
  );
}

const TEST_TOKEN = "test-only-operator-token-for-fixture";

async function login() {
  fireEvent.change(screen.getByLabelText("Erişim anahtarı"), { target: { value: TEST_TOKEN } });
  fireEvent.click(screen.getByRole("button", { name: "Giriş yap" }));
  await screen.findByRole("tab", { name: "Sistem Sağlığı" });
}

describe("App", () => {
  beforeEach(() => {
    vi.unstubAllGlobals();
    window.history.replaceState(null, "", "/");
    localStorage.clear();
  });

  it("shows paper-only system health from the API", async () => {
    mockFetch({ "/api/health/detailed": health });
    render(<App />);
    expect(screen.getByText("PAPER TRADING")).toBeInTheDocument();
    await login();
    fireEvent.click(screen.getByRole("tab", { name: "Sistem Sağlığı" }));
    await waitFor(() => expect(screen.getByText(/FOUNDATION V2.0.001/)).toBeInTheDocument());
    expect(screen.getByText(/gerçek emir yok/)).toBeInTheDocument();
    expect(screen.getAllByText("Bağlı değil").length).toBeGreaterThan(0);
  });

  it("shows backend errors instead of fake data", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      if (url === "/api/auth/verify") return new Response(null, { status: 204 });
      throw new Error("offline");
    }));
    render(<App />);
    await login();
    fireEvent.click(screen.getByRole("tab", { name: "Sistem Sağlığı" }));
    await waitFor(() => expect(screen.getByText(/Backend'e ulaşılamadı: offline/)).toBeInTheDocument());
  });

  it("lists AI integrations with honest status", async () => {
    mockFetch({ "/api/health/detailed": health, "/api/ai/integrations": integrations, "/api/ai/models": [], "/api/ai/jobs": [], "/api/data/sources": [] });
    render(<App />);
    await login();
    fireEvent.click(screen.getByRole("tab", { name: "Merkezi Akademi" }));
    await waitFor(() => expect(screen.getByText("LightGBM")).toBeInTheDocument());
    expect(screen.getByText("Kurulu değil")).toBeInTheDocument();
    expect(screen.getByText(/0 tanesi kullanıma hazır/)).toBeInTheDocument();
  });

  it("shows an empty state when no paper accounts exist", async () => {
    mockFetch({ "/api/health/detailed": health, "/api/paper/accounts": [] });
    render(<App />);
    await login();
    fireEvent.click(screen.getByRole("tab", { name: "Paper" }));
    await waitFor(() => expect(screen.getByText("Henüz paper hesap yok.")).toBeInTheDocument());
  });
  it("rejects invalid keys and never renders the private dashboard", async () => {
    const fetchMock = vi.fn(async () => new Response(null, { status: 401 }));
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    expect(screen.queryByRole("tab", { name: "Sistem Sağlığı" })).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Erişim anahtarı"), { target: { value: TEST_TOKEN } });
    fireEvent.click(screen.getByRole("button", { name: "Giriş yap" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Erişim anahtarı geçersiz.");
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("tab", { name: "Sistem Sağlığı" })).not.toBeInTheDocument();
  });

  it("sends authorization, does not persist the token and logs out", async () => {
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      const authorization = new Headers(init?.headers).get("Authorization");
      if (authorization !== `Bearer ${TEST_TOKEN}`) return new Response(null, { status: 401 });
      if (url === "/api/auth/verify") return new Response(null, { status: 204 });
      return new Response(JSON.stringify(health), { status: 200 });
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    await login();
    fireEvent.click(screen.getByRole("tab", { name: "Sistem Sağlığı" }));
    await screen.findByText(/FOUNDATION V2.0.001/);
    expect(JSON.stringify(localStorage)).not.toContain(TEST_TOKEN);
    expect(JSON.stringify(sessionStorage)).not.toContain(TEST_TOKEN);
    fireEvent.click(screen.getByRole("button", { name: "Çıkış yap" }));
    expect(screen.getByRole("button", { name: "Giriş yap" })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Sistem Sağlığı" })).not.toBeInTheDocument();
  });

  it("opens data center and displays measured candle quality", async () => {
    const sources = [{
      id: "updates_nasdaq", name: "History", markets: ["nasdaq"], is_free: true,
      requires_network: false, state: "ready", detail: "historical_updates_only",
    }];
    const report = {
      market_id: "nasdaq", adapter_id: "updates_nasdaq", symbol: "XNAS:ABC", timeframe: "1d",
      sample_limit: 1000, sample_only: true, status: "structural_checks_passed",
      execution_allowed: false,
      quality: {
        rows: 2, first_open: "2026-01-01T00:00:00+00:00", last_open: "2026-01-02T00:00:00+00:00",
        invalid_rows: 0, duplicate_rows: 0, out_of_order_rows: 0, unclosed_rows: 0,
        candidate_missing_bars: 0, irregular_intervals: 0, gap_scope: "not_assessed_daily_or_unscoped",
      },
    };
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      if (url === "/api/auth/verify") return new Response(null, { status: 204 });
      if (url === "/api/health/detailed") return new Response(JSON.stringify(health));
      if (url === "/api/data/sources") return new Response(JSON.stringify(sources));
      if (url.startsWith("/api/data/quality?")) return new Response(JSON.stringify(report));
      return new Response(null, { status: 404 });
    }));
    render(<App />);
    await login();
    fireEvent.click(screen.getByRole("tab", { name: "Veri Kaynakları" }));
    await screen.findByRole("option", { name: "updates_nasdaq" });
    fireEvent.change(screen.getByLabelText("Enstrüman kimliği"), { target: { value: "XNAS:ABC" } });
    fireEvent.click(screen.getByRole("button", { name: "Veriyi kontrol et" }));
    expect(await screen.findByText("Yapısal kontroller geçti")).toBeInTheDocument();
    expect(screen.getByText(/tam veri veya işlem onayı değildir/)).toBeInTheDocument();
  });

  it("runs historical equity research using operator parameters without sending orders", async () => {
    const sources = [{
      id: "csv_bist", name: "History", markets: ["bist"], is_free: true,
      requires_network: false, state: "ready", detail: "test fixture",
    }];
    const report = {
      market_id: "bist", instrument_id: "ABC", status: "RESEARCH_COMPLETE",
      reason: "HISTORICAL_SIMULATION_NOT_EXECUTION", currency: "TRY",
      latest_bias: "LONG_BIAS", sample_limit: 500, quality: { rows: 55 },
      metrics: {
        initial_cash: "10000", ending_equity_close_mark: "10020",
        net_pnl_close_mark: "20", return_pct: "0.2",
        max_drawdown_pct_close_marks: "0.1", fees_paid: "1", simulated_trade_count: 1,
      },
      recent_simulated_trades: [],
    };
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      expect(init?.method ?? "GET").toBe("GET");
      if (url === "/api/auth/verify") return new Response(null, { status: 204 });
      if (url === "/api/health/detailed") return new Response(JSON.stringify(health));
      if (url === "/api/data/sources") return new Response(JSON.stringify(sources));
      if (url.startsWith("/api/markets/bist/equity-research?")) {
        const params = new URLSearchParams(url.split("?")[1]);
        expect(params.get("initial_cash")).toBe("10000");
        expect(params.get("entry_budget")).toBe("1000");
        expect(params.get("fee_bps")).toBe("10");
        expect(params.get("slippage_bps")).toBe("20");
        expect(params.get("adapter_id")).toBe("csv_bist");
        return new Response(JSON.stringify(report));
      }
      return new Response(null, { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    await login();
    fireEvent.click(screen.getByRole("tab", { name: "Hisse Tarayıcı" }));
    await screen.findByRole("option", { name: "csv_bist — ready" });
    fireEvent.change(screen.getByLabelText("Enstrüman kimliği"), { target: { value: "ABC" } });
    fireEvent.change(screen.getByLabelText("Araştırma sermayesi (TRY)"), { target: { value: "10000" } });
    fireEvent.change(screen.getByLabelText("Azami işlem bütçesi (TRY)"), { target: { value: "1000" } });
    fireEvent.change(screen.getByLabelText("Komisyon (baz puan)"), { target: { value: "10" } });
    fireEvent.change(screen.getByLabelText("Fiyat kayması (baz puan)"), { target: { value: "20" } });
    fireEvent.click(screen.getByRole("button", { name: "Geçmiş veri testini çalıştır" }));
    expect(await screen.findByText(/Geçmiş veri simülasyonu tamamlandı/)).toBeInTheDocument();
    expect(screen.getByText("LONG_BIAS")).toBeInTheDocument();
    expect(screen.getByText(/gerçekleşmiş performans değildir/)).toBeInTheDocument();
  });

  it("registers a research model, starts training, and displays artifact verification", async () => {
    const ready = [{ ...integrations[0], status: "ready", package_installed: true, adapter_implemented: true }];
    const model = { id: 12, name: "BIST Research", integration: "lightgbm", market_id: "bist", version: 1, status: "registered", metrics: null };
    const sources = [{ id: "csv_bist", name: "Local", markets: ["bist"], is_free: true, requires_network: false, state: "ready", detail: "fixture" }];
    const scores = { accuracy: 0.6, majority_accuracy: 0.55, balanced_accuracy: 0.6, brier_loss: 0.22 };
    const job = { id: 34, model_id: 12, status: "succeeded", dataset: { adapter_id: "csv_bist", symbol: "ABC", timeframe: "1d" }, error: null, metrics: { train_rows: 150, validation: scores, test: scores, baseline_gate: "PASS", artifact_persisted: true, execution_authorized: false } };
    let registered = false;
    let submitted = false;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      const response = (data: unknown) => new Response(JSON.stringify(data));
      if (url === "/api/auth/verify") return new Response(null, { status: 204 });
      if (url === "/api/health/detailed") return response(health);
      if (url === "/api/ai/integrations") return response(ready);
      if (url === "/api/data/sources") return response(sources);
      if (url === "/api/ai/models" && init?.method === "POST") {
        expect(JSON.parse(String(init.body))).toEqual({ name: "BIST Research", integration: "lightgbm", market_id: "bist", params: {} });
        registered = true;
        return response(model);
      }
      if (url === "/api/ai/models") return response(registered ? [model] : []);
      if (url === "/api/ai/models/12/train" && init?.method === "POST") {
        expect(JSON.parse(String(init.body))).toEqual({ adapter_id: "csv_bist", symbol: "ABC", timeframe: "1d" });
        submitted = true;
        return response(job);
      }
      if (url === "/api/ai/jobs") return response(submitted ? [job] : []);
      if (url === "/api/ai/jobs/34/artifact") return response({ job_id: 34, model_id: 12, format: "lightgbm_native_text_v1", sha256: "fixture", byte_count: 123, integrity_verified: true, execution_authorized: false });
      return new Response(null, { status: 404 });
    }));
    render(<App />);
    await login();
    fireEvent.click(screen.getByRole("tab", { name: "Merkezi Akademi" }));
    fireEvent.change(await screen.findByLabelText("Model adı"), { target: { value: "BIST Research" } });
    fireEvent.click(screen.getByRole("button", { name: "Model sürümü oluştur" }));
    await screen.findByRole("option", { name: "BIST Research v1 · bist · lightgbm" });
    fireEvent.change(screen.getByLabelText("Eğitim enstrümanı"), { target: { value: "ABC" } });
    await waitFor(() => expect(screen.getByRole("button", { name: "Araştırma eğitimini başlat" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "Araştırma eğitimini başlat" }));
    expect(await screen.findByText("Görev #34 · ABC")).toBeInTheDocument();
    expect(screen.getByText("PASS")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Model kaydını doğrula" }));
    expect(await screen.findByText("Bütünlük: Doğrulandı · 123 bayt")).toBeInTheDocument();
    expect(screen.getByText(/Araştırma sonucu; işlem yetkisi yok/)).toBeInTheDocument();
  });

  it("opens the unified terminal without fabricating balances, news or agent connectivity", async () => {
    const overview = {
      observed_at: "2026-12-15T00:00:00+00:00",
      trading_mode: "paper", real_orders_allowed: false, internal_kill_switch_active: false,
      portfolio: { totals_by_currency: [], accounts: [], positions: [], position_count: 0, positions_truncated: false, daily_equity_change: null },
      markets: [{
        id: "nasdaq", name: "NASDAQ", state: "not_configured", session_open_now: false,
        execution_quote_configured: false, paper_accounts: 0, open_positions: 0, last_paper_fill_at: null,
        risk: { trading_enabled: true, kill_switch_active: false, max_daily_loss: "250", max_drawdown_pct: "20", max_open_positions: 5 },
        auto_paper: "BLOCKED", blockers: ["operator_quote_feed_missing", "operator_activation_required"],
        strategy: "EQUITY_SMA20_50", promoted_ai_model: null, model_promotion_requires_operator: true,
        worker: {
          market_id: "nasdaq", strategy: "EQUITY_SMA20_50", enabled: false, thread_alive: false, account_id: null,
          state: "STOPPED", reason: "not_activated", heartbeat_at: null, last_cycle_at: null, last_price_at: null,
          last_signal: null, last_signal_at: null, cycles: 0, approved_at: null, interval_seconds: 60, real_orders_allowed: false,
        },
        ai_model: { status: "MODEL_NOT_CONNECTED" }, no_trade_reason: "not_activated", academy_feedback_count: 0,
        history: { closed_trades: 0, last_closed_at: null, open_trades: 0 }, auto_account: null,
      }, {
        id: "xetra", name: "XETRA", state: "not_configured", session_open_now: true,
        execution_quote_configured: true, paper_accounts: 1, open_positions: 1, last_paper_fill_at: "2026-12-15T09:30:00+00:00",
        risk: { trading_enabled: true, kill_switch_active: false, max_daily_loss: "250", max_drawdown_pct: "20", max_open_positions: 5 },
        auto_paper: "HOLD", blockers: [], strategy: "EQUITY_SMA20_50", promoted_ai_model: null, model_promotion_requires_operator: true,
        worker: {
          market_id: "xetra", strategy: "EQUITY_SMA20_50", enabled: true, thread_alive: true, account_id: 7,
          state: "HOLD", reason: "signal_already_executed", heartbeat_at: "2026-12-15T10:00:00+00:00", last_cycle_at: "2026-12-15T10:00:00+00:00",
          last_price_at: "2026-12-15T09:59:58+00:00", last_signal: "long", last_signal_at: "2026-12-14T16:30:00+00:00",
          cycles: 12, approved_at: "2026-12-15T09:00:00+00:00", interval_seconds: 60, real_orders_allowed: false,
        },
        ai_model: { status: "MODEL_NOT_CONNECTED" }, no_trade_reason: "signal_already_executed", academy_feedback_count: 3,
        history: { closed_trades: 3, last_closed_at: "2026-12-14T15:00:00+00:00", open_trades: 1 },
        auto_account: { id: 7, currency: "EUR", cash: "9000", equity: "10120", daily_pnl: null, total_pnl: "120", open_positions: 1, drawdown_pct: "0" },
      }],
      academy: { integrations: [], jobs: { queued: 0, running: 0, succeeded: 0, failed: 0 } },
      office: { state: "not_connected", health: null },
      etre: { status: "not_configured", cycle_fresh: false, summary: null },
      bealod: { worker_running: false, watches: [], max_open_positions: 5 },
      news: { status: "not_configured", items: [] },
    };
    mockFetch({ "/api/dashboard": overview, "/api/paper/accounts": [] });
    render(<App />);
    await login();
    expect(await screen.findByText("Portföy merkezi")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Ana Sayfa" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("Henüz iç Paper hesabı yok.")).toBeInTheDocument();
    expect(screen.getByText("Haber kaynağı henüz bağlı değil.")).toBeInTheDocument();
    expect(screen.getAllByText("Strateji: EQUITY_SMA20_50").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Engelli").length).toBeGreaterThan(0);
    expect(screen.getByText("İşlem yok: Lisanslı fiyat akışı dosyası yok; Operatör etkinleştirmesi bekleniyor")).toBeInTheDocument();
    expect(screen.getByText("Otomatik Paper hesabı bağlı değil")).toBeInTheDocument();
    expect(screen.getAllByText("AI: Model bağlı değil")).toHaveLength(2);
    // A worker that holds is never shown as running; unknown daily P/L stays unknown.
    expect(screen.getAllByText("Bekle (sinyal yok)").length).toBeGreaterThan(0);
    expect(screen.queryByText(/Otomatik Paper çalışıyor/)).not.toBeInTheDocument();
    expect(screen.getByText("İşlem yok: Sinyal zaten işlendi")).toBeInTheDocument();
    expect(screen.getByText("1 açık · 3 kapanan işlem · Academy 3")).toBeInTheDocument();
    expect(screen.getByText("bilinmiyor")).toBeInTheDocument();
    expect(screen.getByText(/Günlük özsermaye değişimi: bilinmiyor/)).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Hisse Tarayıcı" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Menüyü aç veya kapat" }));
    expect(screen.getByRole("button", { name: "Menüyü aç veya kapat" })).toHaveAttribute("aria-expanded", "true");
    fireEvent.click(screen.getByRole("button", { name: "Hesaplar" }));
    expect(await screen.findByText("Henüz paper hesap yok.")).toBeInTheDocument();
  });


  it("shows a BLOCKED market screen without inventing prices and keeps real orders off", async () => {
    mockFetch({
      "/api/auto-paper/nasdaq": {
        status: { market_id: "nasdaq", strategy: "EQUITY_SMA20_50_BASELINE_V1", enabled: false, thread_alive: false, account_id: null, state: "BLOCKED", reason: null, last_price_at: null, last_signal: null, last_signal_at: null, ai_model: null, real_orders_allowed: false },
        blocker: "operator_quote_feed_missing", trades: [], academy: {},
      },
      "/api/paper/accounts": [],
      "/api/risk": { kill_switch_active: false, kill_switch_scope: "alodbe_internal_paper_only", external_markets: [], external_risk_linked: false, limits: {} },
      "/api/data/sources": [],
      "/api/academy/replays?market_id=nasdaq": [],
      "/api/dashboard": undefined,
    });
    render(<App />);
    await login();
    fireEvent.click(screen.getByRole("tab", { name: "NASDAQ" }));
    expect(await screen.findByText("Lisanslı fiyat akışı dosyası yok")).toBeInTheDocument();
    expect(screen.getByText("Engelli")).toBeInTheDocument();
    expect(screen.getByText("Kapalı")).toBeInTheDocument();
    expect(screen.getByText("Henüz otomatik paper işlemi yok.")).toBeInTheDocument();
    expect(screen.getByText("Bu piyasa için replay çalıştırılmadı.")).toBeInTheDocument();
  });

  it("runs an equity replay that is labelled as research, not live performance", async () => {
    const run = {
      id: 3, market_id: "bist", symbol: "THYAO", adapter_id: "csv_bist", timeframe: "1d", currency: "TRY",
      mode: "REPLAY", status: "completed", error: null, created_at: "2026-12-15T00:00:00+00:00", counts_as_live_performance: false,
      report: {
        metrics: { closed_trades: 4, win_rate: "0.5000", profit_factor: "1.2000", max_drawdown_pct: "3.1000", total_return_pct: "2.0000", sharpe: null, sortino: null, ratio_note: "insufficient_sample" },
        trades: [{ seq: 1, entry_at: "2026-01-05T00:00:00+00:00", entry_price: "10", quantity: "100", exit_at: null, exit_price: null, exit_reason: null, commission: "1", slippage: "0.5", net_pnl: null, status: "open" }],
        open_positions: [], final_equity: "10200", net_pnl: "200", input_sha256: "a".repeat(64), first_bar: null, last_bar: null,
        equity_curve: [["2026-01-01", "10000"], ["2026-01-02", "10200"]],
        data_quality: { status: "OK", gap_count: 0, corporate_action_count: 0 },
      },
    };
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      if (url === "/api/auth/verify") return new Response(null, { status: 204 });
      if (url === "/api/data/sources") return new Response(JSON.stringify([{ id: "csv_bist", name: "Local", markets: ["bist"], is_free: true, requires_network: false, state: "ready", detail: "" }]), { status: 200 });
      if (url === "/api/academy/replays" && init?.method === "POST") {
        expect(JSON.parse(String(init.body))).toMatchObject({ market_id: "bist", adapter_id: "csv_bist", symbol: "THYAO", timeframe: "1d" });
        return new Response(JSON.stringify(run), { status: 200 });
      }
      if (url === "/api/academy/replays") return new Response("[]", { status: 200 });
      return new Response(JSON.stringify({ detail: "nf" }), { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    await login();
    fireEvent.click(screen.getByRole("tab", { name: "Replay ve Backtest" }));
    fireEvent.change(await screen.findByRole("combobox", { name: "Piyasa" }), { target: { value: "bist" } });
    await screen.findByRole("option", { name: "csv_bist" });
    fireEvent.change(screen.getByLabelText("Sembol"), { target: { value: "thyao" } });
    fireEvent.click(screen.getByRole("button", { name: "Replay çalıştır" }));
    expect(await screen.findByText("200 TRY")).toBeInTheDocument();
    expect(screen.getByText(/örnek yetersiz/)).toBeInTheDocument();
    expect(screen.getByText(/canlı performans sayılmaz/)).toBeInTheDocument();
  });

  it("lists AI tools that are not integrated instead of showing them as ready", async () => {
    mockFetch({
      "/api/ai/integrations": integrations,
      "/api/ai/integrations/not-integrated": [{ id: "freqai", name: "FreqAI", state: "NOT_INTEGRATED", reason: "excluded" }],
      "/api/ai/models": [],
    });
    render(<App />);
    await login();
    fireEvent.click(screen.getByRole("tab", { name: "AI Modelleri" }));
    expect(await screen.findByText("FreqAI")).toBeInTheDocument();
    expect(screen.getByText("entegre değil")).toBeInTheDocument();
  });
});

it("opens the chart and scoped news in all six terminals", async () => {
  window.history.replaceState(null, "", "/#/home");
  localStorage.clear();
  const labels = {
    bist: "BIST", nasdaq: "NASDAQ", nyse: "NYSE", xetra: "XETRA",
    binance_futures: "Binance Futures USDM", bealod_solana: "BEALOD Solana",
  };
  const chartRequests: string[] = [];
  const newsRegions = ["tr", "us", "us", "europe", "binance_usdm", "solana"];
  const newsRequests: string[] = [];
  const response = (data: unknown) => new Response(JSON.stringify(data));
  vi.stubGlobal("fetch", vi.fn(async (raw: string) => {
    const url = new URL(raw, "http://localhost");
    const market = url.searchParams.get("market_id");
    if (url.pathname === "/api/auth/verify") return new Response(null, { status: 204 });
    if (url.pathname === "/api/data/chart-series") return response({
      market_id: market, items: [{ market_id: market, adapter_id: `csv_${market}`, symbol: `FIX-${market}`, timeframe: "1d" }],
    });
    if (url.pathname === "/api/data/chart") {
      chartRequests.push(url.searchParams.get("symbol") ?? "");
      return response({
        market_id: market, adapter_id: `csv_${market}`, symbol: `FIX-${market}`, timeframe: "1d",
        bars: [
          { t: "2026-12-10T00:00:00Z", o: "10", h: "12", l: "9", c: "11", v: "50" },
          { t: "2026-12-11T00:00:00Z", o: "11", h: "13", l: "10", c: "12", v: "61" },
        ], price_kind: "HISTORY",
      });
    }
    if (url.pathname === "/api/research/news/feed") {
      const region = url.searchParams.get("region") ?? "";
      newsRequests.push(region);
      return response({
        items: [{
          title: `Duyuru testi ${region}`, url: "https://example.invalid/", publisher: "Fixture",
          published_on: "2026-12-10", published_at: null, region,
          event_kind: "rates", source_state: "ready",
        }],
        sources: [], observed_at: "2026-12-16T00:00:00Z",
      });
    }
    return new Response(JSON.stringify({ detail: "test_no_data" }), { status: 404 });
  }));
  render(<App />);
  await login();
  for (const [index, [market, label]] of Object.entries(labels).entries()) {
    fireEvent.click(screen.getByRole("tab", { name: label }));
    expect(await screen.findByRole("img", { name: `FIX-${market} 1d` })).toBeInTheDocument();
    expect(await screen.findByRole("link", { name: `Duyuru testi ${newsRegions[index]}` })).toBeInTheDocument();
  }
  expect(newsRequests).toEqual(newsRegions);
  expect(chartRequests).toEqual(Object.keys(labels).map(market => `FIX-${market}`));
});
