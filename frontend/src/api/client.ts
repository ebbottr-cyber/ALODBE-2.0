import type { NewsFeed, NewsRegion } from "./types";
import type { ArtifactEvaluation, BealodCandidates, BinanceQuote, ObservationSources, SolanaPools, TechnicalScan, PaperFillPage } from "./types";
import type { AcademyFeedback, ArchiveCoverage, CrossAssetResult, DcfAssumptions, DcfResult, InstrumentPage, InstrumentSelection } from "./types";
import type { AutoWorkerDetail, ChartData, NotIntegratedTool, PaperPosition, ReplayRun, LearningReport, LearningRequest, OptimizationRun, AcademyJob, AcademyModel, ResearchArtifact, AIIntegration, BealodShadowStatus, DataQuality, DataSourceStatus, EquityResearch, EtreStatus, HealthDetailed, Market, PaperAccount, RiskOverview, OfficeHealth, OfficeSnapshot, TerminalOverview } from "./types";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

// Memory only: never write the operator token to localStorage, URLs or the service worker.
let accessToken: string | null = null;

export function clearAccessToken() {
  accessToken = null;
}

export async function authenticate(token: string): Promise<void> {
  const res = await fetch("/api/auth/verify", {
    method: "GET",
    headers: { Authorization: `Bearer ${token}` },
    cache: "no-store",
    redirect: "error",
  });
  if (res.status !== 204) {
    throw new ApiError(res.status, res.status === 401 ? "Erişim anahtarı geçersiz." : "Giriş doğrulanamadı.");
  }
  accessToken = token;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  headers.set("Content-Type", "application/json");
  const token = accessToken;
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const res = await fetch(path, {
    ...init,
    headers,
    cache: "no-store",
    redirect: "error",
  });
  if (res.status === 401 && token && token === accessToken) {
    clearAccessToken();
    window.dispatchEvent(new Event("alodbe-auth-expired"));
  }
  const text = await res.text();
  const body = text ? JSON.parse(text) : null;
  // /health/detailed returns 503 with a body when degraded: still useful to show.
  if (!res.ok && !(path === "/api/health/detailed" && res.status === 503 && body)) {
    const detail = body && typeof body.detail === "string" ? body.detail : res.statusText;
    throw new ApiError(res.status, detail);
  }
  return body as T;
}

export const api = {
  dashboard: () => request<TerminalOverview>("/api/dashboard"),
  health: () => request<HealthDetailed>("/api/health/detailed"),
  officeStatus: () => request<OfficeHealth>("/api/office/status"),
  officeSnapshot: () => request<OfficeSnapshot>("/api/office/snapshot"),
  markets: () => request<Market[]>("/api/markets"),
  etreStatus: () => request<EtreStatus>("/api/markets/binance_futures/etre"),
  bealodShadow: () => request<BealodShadowStatus>("/api/markets/bealod_solana/shadow"),
  risk: () => request<RiskOverview>("/api/risk"),
  setKillSwitch: (active: boolean) =>
    request<{ kill_switch_active: boolean }>("/api/risk/kill-switch", {
      method: "POST",
      body: JSON.stringify({ active }),
    }),
  accounts: () => request<PaperAccount[]>("/api/paper/accounts"),
  createAccount: (b: { name: string; market_id: string; initial_cash: string; fee_bps: string }) =>
    request<PaperAccount>("/api/paper/accounts", { method: "POST", body: JSON.stringify(b) }),
  integrations: () => request<AIIntegration[]>("/api/ai/integrations"),
  models: () => request<AcademyModel[]>("/api/ai/models"),
  trainingJobs: () => request<AcademyJob[]>("/api/ai/jobs"),
  registerModel: (b: { name: string; integration: string; market_id: string }) =>
    request<AcademyModel>("/api/ai/models", { method: "POST", body: JSON.stringify({ ...b, params: {} }) }),
  trainModel: (id: number, b: { adapter_id: string; symbol: string; timeframe: "1d" }) =>
    request<AcademyJob>(`/api/ai/models/${id}/train`, { method: "POST", body: JSON.stringify(b) }),
  dcf: (body: DcfAssumptions) => request<DcfResult>("/api/research/valuation/dcf", {
    method: "POST", body: JSON.stringify(body),
  }),
  evaluateArtifact: (id: number, compareId?: number) => request<ArtifactEvaluation>(
    `/api/ai/jobs/${id}/evaluation${compareId ? `?compare_job_id=${compareId}` : ""}`,
  ),
  researchArtifact: (id: number) => request<ResearchArtifact>(`/api/ai/jobs/${id}/artifact`),
  observationSources: () => request<ObservationSources>("/api/data/observations"),
  binanceQuote: (symbol: string, side: "buy" | "sell") =>
    request<BinanceQuote>(`/api/data/observations/binance/${encodeURIComponent(symbol)}?side=${side}`),
  solanaPools: (mint: string) =>
    request<SolanaPools>(`/api/data/observations/solana/${encodeURIComponent(mint)}`),
  bealodCandidates: () => request<BealodCandidates>("/api/data/bealod/candidates"),
  dataSources: () => request<DataSourceStatus[]>("/api/data/sources"),
  academyFeedback: () => request<AcademyFeedback>("/api/academy/v2?limit=25"),
  learning: () => request<LearningReport>("/api/academy/learning"),
  learningRequests: () => request<LearningRequest[]>("/api/academy/requests"),
  refreshLearningRequests: () =>
    request<LearningRequest[]>("/api/academy/requests/refresh", { method: "POST" }),
  optimizations: () => request<OptimizationRun[]>("/api/academy/optimizations"),
  startOptimization: (b: { market_id: string; adapter_id: string; symbol: string; timeframe: string }) =>
    request<OptimizationRun>("/api/academy/optimizations", { method: "POST", body: JSON.stringify(b) }),
  equityResearch: (market: string, params: Record<string, string>) =>
    request<EquityResearch>(`/api/markets/${encodeURIComponent(market)}/equity-research?${new URLSearchParams(params)}`),
  autoWorker: (market: string) => request<AutoWorkerDetail>(`/api/auto-paper/${encodeURIComponent(market)}`),
  activateAuto: (market: string, body: { account_id: number; confirmation: string; note: string }) =>
    request<AutoWorkerDetail["status"]>(`/api/auto-paper/${encodeURIComponent(market)}/activate`, {
      method: "POST", body: JSON.stringify(body),
    }),
  startAuto: (market: string) => request<AutoWorkerDetail["status"]>(
    `/api/auto-paper/${encodeURIComponent(market)}/start`, { method: "POST" },
  ),
  stopAuto: (market: string) => request<AutoWorkerDetail["status"]>(
    `/api/auto-paper/${encodeURIComponent(market)}/stop`, {
      method: "POST", body: JSON.stringify({ note: "Terminalden durduruldu." }),
    },
  ),
  market: (market: string) => request<Market>(`/api/markets/${encodeURIComponent(market)}`),
  instruments: (market: string, q: string, after = "", signal?: AbortSignal) =>
    request<InstrumentPage>(`/api/data/instruments?${new URLSearchParams({ market_id: market, q, after })}`, { signal }),
  history: () => request<ArchiveCoverage>("/api/data/history"),
  news: (region?: NewsRegion) =>
    request<NewsFeed>(`/api/research/news/feed${region ? `?${new URLSearchParams({ region })}` : ""}`),
  technicalScan: (params: { market_id: string; q: string; after: string; profile: string }) =>
    request<TechnicalScan>(`/api/research/technical-scan?${new URLSearchParams(params)}`),
  crossAsset: (a: InstrumentSelection, b: InstrumentSelection, lag: number) =>
    request<CrossAssetResult>(`/api/research/cross-asset?${new URLSearchParams({
      market_id: a.market_id, adapter_id: a.adapter_id, symbol: a.symbol,
      other_market_id: b.market_id, other_adapter_id: b.adapter_id, other_symbol: b.symbol, lag: String(lag),
    })}`),
  fills: (accountId: number, cursor: PaperFillPage["next_cursor"]) => {
    const query = cursor ? `?${new URLSearchParams({ before_at: cursor.at, before_id: String(cursor.id) })}` : "";
    return request<PaperFillPage>(`/api/research/paper-fills/${accountId}${query}`);
  },
  positions: (accountId: number) => request<PaperPosition[]>(`/api/paper/accounts/${accountId}/positions`),
  chartSeries: (market: string) =>
    request<{ market_id: string; items: InstrumentSelection[] }>(
      `/api/data/chart-series?${new URLSearchParams({ market_id: market })}`),
  chart: (params: InstrumentSelection, signal?: AbortSignal) =>
    request<ChartData>(`/api/data/chart?${new URLSearchParams({ ...params })}`, { signal }),
  replays: (market?: string) =>
    request<ReplayRun[]>(`/api/academy/replays${market ? `?market_id=${encodeURIComponent(market)}` : ""}`),
  replay: (id: number) => request<ReplayRun>(`/api/academy/replays/${id}`),
  runReplay: (b: { market_id: string; symbol: string; adapter_id: string; timeframe: string; start?: string; end?: string }) =>
    request<ReplayRun>("/api/academy/replays", { method: "POST", body: JSON.stringify(b) }),
  notIntegrated: () => request<NotIntegratedTool[]>("/api/ai/integrations/not-integrated"),
  checkQuality: (params: { market_id: string; adapter_id: string; symbol: string; timeframe: string }) =>
    request<DataQuality>(`/api/data/quality?${new URLSearchParams(params)}`),
};
