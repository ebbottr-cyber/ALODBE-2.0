import type { AIIntegration, HealthDetailed, Market, PaperAccount, RiskOverview } from "./types";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
  });
  const text = await res.text();
  const body = text ? JSON.parse(text) : null;
  // /health/detailed returns 503 with a body when degraded: still useful to show.
  if (!res.ok && !(res.status === 503 && body)) {
    const detail = body && typeof body.detail === "string" ? body.detail : res.statusText;
    throw new ApiError(res.status, detail);
  }
  return body as T;
}

export const api = {
  health: () => request<HealthDetailed>("/api/health/detailed"),
  markets: () => request<Market[]>("/api/markets"),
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
};
