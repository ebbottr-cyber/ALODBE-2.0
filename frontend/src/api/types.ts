export interface ResearchResources {
  scope: "single_backend_research_admission";
  active_workload: "training" | "simulation" | null;
  admission_allowed: boolean;
  reason: string;
  memory_reason: string;
  total_mib: number | null;
  available_mib: number | null;
  used_pct: number | null;
  min_available_mib: number;
  max_used_pct: number;
  hard_memory_limit: false;
  existing_services_controlled: false;
}

export interface HealthDetailed {
  research_resources?: ResearchResources;
  status: "ok" | "degraded";
  foundation: string;
  version: string;
  time: string;
  uptime_seconds: number;
  checks: Record<string, "ok" | "fail">;
  trading_mode: "paper";
  live_trading_enabled: boolean;
  kill_switch_active: boolean;
  database: { ok: boolean; journal_mode?: string; schema_version?: number; error?: string };
  markets: { id: string; state: string; session_open_now: boolean; execution_quote_configured: boolean }[];
  data_sources: { id: string; state: string; detail: string }[];
  ai_integrations: { id: string; status: string }[];
  ai_integrations_ready: number;
  ai_office: string;
  runtime: { python: string; platform: string; port: number };
}

export interface Market {
  id: string;
  name: string;
  asset_class: string;
  quote_currency: string;
  timezone: string;
  is_24_7: boolean;
  session: { open: string; close: string; weekdays: number[] } | null;
  session_open_now: boolean;
  supports_short: boolean;
  max_leverage: string;
  state: string;
  execution_quote_configured: boolean;
  live_trading: false;
  data_sources: string[];
  notes: string[];
}

export interface RiskLimits {
  trading_enabled: boolean;
  max_order_notional: string;
  max_position_notional: string;
  max_leverage: string;
  max_open_positions: number;
  max_daily_loss: string;
  allow_short: boolean;
  enforce_session: boolean;
  max_drawdown_pct?: string;
}

export interface RiskOverview {
  kill_switch_active: boolean;
  kill_switch_scope: "alodbe_internal_paper_only";
  external_markets: string[];
  external_risk_linked: boolean;
  limits: Record<string, RiskLimits>;
}

export interface PaperAccount {
  id: number;
  name: string;
  market_id: string;
  currency: string;
  initial_cash: string;
  cash: string;
  fee_bps: string;
  equity: string;
  gross_exposure: string;
  open_positions: number;
  marking: string;
  created_at: string;
}

export interface AIIntegration {
  id: string;
  name: string;
  role: string;
  status: "not_installed" | "installed_adapter_pending" | "ready";
  package_installed: boolean;
  adapter_implemented: boolean;
  install_hint: string;
  capabilities: string[];
  license: string;
  notes: string[];
}


export interface DataSourceStatus {
  id: string;
  name: string;
  markets: string[];
  is_free: boolean;
  requires_network: boolean;
  state: string;
  detail: string;
}

export interface DataQuality {
  market_id: string;
  adapter_id: string;
  symbol: string;
  timeframe: string;
  sample_limit: number;
  sample_only: true;
  status: "rejected" | "gap_review_required" | "structural_checks_passed";
  quality: {
    rows: number;
    first_open: string | null;
    last_open: string | null;
    invalid_rows: number;
    duplicate_rows: number;
    out_of_order_rows: number;
    unclosed_rows: number;
    candidate_missing_bars: number;
    irregular_intervals: number;
    gap_scope: string;
  };
  execution_allowed: false;
}

export interface EtreStatus {
  strategy: string;
  status: "not_configured" | "fresh_report" | "stale" | "worker_not_running" | "unavailable_or_invalid";
  entry_enabled_reported: boolean | null;
  cycle_fresh: boolean;
  entry_ready_reported: boolean;
  last_cycle: number | null;
  blocked_reported?: boolean;
  central_risk_linked: false;
  worker_identity_verified: false;
  real_orders_allowed: false;
  summary: { currency: "USDT"; equity: number | null; realized_pnl: number | null;
    unrealized_pnl: number | null; funding_pnl: number | null; fees_paid: number | null;
    open_positions: number | null } | null;
}

export interface BealodShadowStatus {
  strategy: string;
  mode: "observation_only";
  auto_scan_requested: boolean;
  worker_running: boolean;
  source_configured: boolean;
  max_open_positions: number;
  reference_entry_budget_usd: string;
  execution_enabled: false;
  real_orders_allowed: false;
  market_timestamp_verified: false;
  watches: {
    mint: string;
    pair_address: string;
    quote_mint: string;
    attempt: { attempted_utc: string; status: string } | null;
    decision: {
      state: "LONG_BIAS" | "FLAT_BIAS" | "HOLD";
      reason: string;
      observations: number;
      signal_at: string | null;
      observed_at: string | null;
      executable: false;
    };
  }[];
}

export interface ExternalReplay {
  engine: "vectorbt" | "nautilus";
  library_version: string;
  execution_assumption: string;
  reconciliation: "MATCH" | "DIFFERENCE";
  mismatch_count: number;
  mismatches: string[];
  planned_orders: number;
  simulated_fills: number;
  fees_paid: string;
  ending_equity_from_fills: string;
  net_pnl_from_fills: string;
}
export interface EquityResearch {
  simulation_engine?: "native" | "vectorbt" | "nautilus";
  external_replay?: ExternalReplay;
  strategy: string;
  market_id: string;
  currency: string;
  adapter_id: string;
  instrument_id: string;
  mode: "historical_research_only";
  status: "BLOCKED" | "RESEARCH_COMPLETE";
  reason: string;
  latest_bias: "HOLD" | "LONG_BIAS" | "FLAT_BIAS";
  execution_enabled: false;
  real_orders_allowed: false;
  sample_only: true;
  sample_limit: number;
  quality: DataQuality["quality"];
  dataset_sha256?: string;
  sma20?: string;
  sma50?: string;
  metrics: {
    initial_cash: string;
    ending_cash: string;
    ending_equity_close_mark: string;
    net_pnl_close_mark: string;
    return_pct: string;
    max_drawdown_pct_close_marks: string;
    fees_paid: string;
    entry_count: number;
    completed_round_trips: number;
    open_quantity: string;
    simulated_trade_count: number;
  } | null;
  recent_simulated_trades: {
    side: "buy" | "sell";
    signal_bar_open_utc: string;
    simulated_open_utc: string;
    quantity: string;
    simulated_price: string;
    fee: string;
  }[];
}

export interface PortfolioResearchMetrics {
  return_pct: number;
  max_drawdown_pct: number;
  trades: number;
  open_position: boolean;
  cash_reference_return_pct: number;
  long_reference_return_pct: number;
}
export interface EconomicResult {
  trades: number;
  net_return: number;
  max_drawdown: number;
  sharpe: number | null;
  sortino: number | null;
  profit_factor: number | null;
  expectancy: number | null;
}
export interface EconomicTest {
  method: string;
  cost_bps_per_side: number;
  model: EconomicResult;
  baseline: EconomicResult;
  double_cost: EconomicResult;
  passed: boolean;
}
export interface ArtifactEvaluation {
  status: "RESEARCH_ONLY";
  execution_authorized: false;
  test_rows: number;
  artifacts: { job_id: number; economic_test?: EconomicTest; policy_test?: PortfolioResearchMetrics }[];
  ensemble: { economic_test: EconomicTest } | null;
}
export interface ResearchMetrics {
  economic?: { validation: EconomicTest; test: EconomicTest };
  economic_gate?: "PASS" | "FAIL";
  feature_importance?: Record<string, number>;
  calibration?: { rows: number };
  worker?: { peak_rss_mib: number | null; elapsed_seconds: number };
  prequential_test?: { applied_delayed_labels: number; drift_events: string[] };
  portfolio_validation?: PortfolioResearchMetrics;
  portfolio_test?: PortfolioResearchMetrics;
  training_steps?: number;
  algorithm?: string;
  dataset_sha256?: string;
  train_rows?: number;
  validation?: { accuracy: number; majority_accuracy: number; balanced_accuracy: number; brier_loss: number };
  test?: { accuracy: number; majority_accuracy: number; balanced_accuracy: number; brier_loss: number };
  baseline_gate?: "PASS" | "FAIL";
  artifact_persisted?: boolean;
  artifact_sha256?: string;
  artifact_format?: string;
  execution_authorized?: false;
}
export interface AcademyModel {
  id: number;
  name: string;
  integration: string;
  market_id: string | null;
  version: number;
  status: string;
  metrics: ResearchMetrics | null;
}
export interface AcademyJob {
  id: number;
  model_id: number;
  status: "queued" | "running" | "succeeded" | "failed";
  dataset: { symbol: string; adapter_id: string; timeframe: string };
  error: string | null;
  metrics: ResearchMetrics | null;
  created_at: string;
  finished_at: string | null;
}
export interface ResearchArtifact {
  job_id: number;
  model_id: number;
  format: string;
  sha256: string;
  byte_count: number;
  integrity_verified: boolean;
  execution_authorized: false;
}

export interface OfficeHealth {
  state: "not_connected" | "health_reachable" | "health_degraded";
  reason: string;
  configured: boolean;
  checked_at: string | null;
  health: { ok: boolean; version: string; db: string; llm: string } | null;
  agent_status_verified: false;
  decision_exchange_enabled: false;
  execution_authorized: false;
  real_orders_allowed: false;
}
export interface OfficeSnapshot {
  schema: "alodbe.office_snapshot.v1";
  observed_at: string;
  scope: "read_only_coordination";
  real_orders_allowed: false;
  office_execution_authorized: false;
  decision_exchange_enabled: false;
  internal_kill_switch_active: boolean;
  external_etre_risk_linked: false;
  markets: { id: string; state: string; paper_accounts_internal: number; external_execution: boolean }[];
  training_job_counts: { queued: number; running: number; succeeded: number; failed: number };
  office_health: OfficeHealth;
}

export interface TerminalCurrencyTotal {
  currency: string;
  initial_cash: string;
  cash: string;
  equity: string;
  net_pnl_last_fill: string;
  open_positions: number;
}
export interface TerminalOverview {
  research_resources?: ResearchResources;
  observed_at: string;
  trading_mode: "paper";
  real_orders_allowed: false;
  internal_kill_switch_active: boolean;
  external_etre_risk_linked: false;
  portfolio: {
    scope: "internal_paper_only";
    marking: "last_fill_price_not_live" | "last_fill_or_server_quote_mark_not_streaming";
    totals_by_currency: TerminalCurrencyTotal[];
    accounts: (TerminalCurrencyTotal & { id: number; name: string; market_id: string })[];
    positions: {
      account_id: number; market_id: string; currency: string; symbol: string;
      quantity: string; avg_price: string; last_fill_price: string;
      unrealized_pnl_last_fill: string; updated_at: string;
    }[];
    position_count: number;
    positions_truncated: boolean;
    daily_equity_change: null;
  };
  markets: TerminalMarket[];
  etre: EtreStatus;
  bealod: BealodShadowStatus;
  academy: {
    integrations: { id: string; status: string }[];
    jobs: { queued: number; running: number; succeeded: number; failed: number };
    model_execution_authorized: false;
  };
  office: OfficeHealth;
  news: {
    status: "not_configured" | "invalid" | "stale" | "local_snapshot";
    source: string | null;
    updated_at: string | null;
    publisher_verified: false;
    network_used: false;
    items: { title: string; url: string; publisher: string; published_at: string }[];
  };
}

export interface TerminalMarket {
  id: string;
  name: string;
  state: string;
  session_open_now: boolean;
  execution_quote_configured: boolean;
  paper_accounts: number;
  open_positions: number;
  last_paper_fill_at: string | null;
  risk: {
    trading_enabled: boolean;
    kill_switch_active: boolean;
    max_daily_loss: string;
    max_drawdown_pct: string;
    max_open_positions: number;
  };
  auto_paper: AutoPaperState;
  blockers: string[];
  strategy: string;
  worker: AutoPaperWorkerStatus;
  ai_model: { status: "MODEL_NOT_CONNECTED" | "MODEL_PROMOTED_INFERENCE_NOT_CONNECTED"; model_id?: number };
  promoted_ai_model: { model_id: number; promoted_at: string } | null;
  model_promotion_requires_operator: true;
  no_trade_reason: string | null;
  academy_feedback_count: number;
  history: { closed_trades: number; last_closed_at: string | null; open_trades: number };
  auto_account: {
    id: number;
    currency: string;
    cash: string;
    equity: string;
    daily_pnl: string | null;
    total_pnl: string;
    open_positions: number;
    drawdown_pct: string;
  } | null;
}

export type AutoPaperState =
  | "STOPPED"
  | "WARMUP"
  | "READY"
  | "AUTO_PAPER_RUNNING"
  | "HOLD"
  | "RISK_STOP"
  | "DATA_STALE"
  | "BLOCKED"
  | "ERROR";

export interface AutoPaperWorkerStatus {
  market_id: string;
  strategy: string;
  enabled: boolean;
  thread_alive: boolean;
  account_id: number | null;
  state: AutoPaperState;
  reason: string | null;
  heartbeat_at: string | null;
  last_cycle_at: string | null;
  last_price_at: string | null;
  last_signal: string | null;
  last_signal_at: string | null;
  cycles: number;
  approved_at: string | null;
  interval_seconds: number;
  real_orders_allowed: false;
}

export interface LearningVerdict {
  status: string;
  trades: number;
  p_mean_return_below_zero?: number;
  p_win_rate_declined?: number;
  signal_score_psi?: number | null;
  feature_drift?: boolean | null;
}

export interface LearningSide {
  trades: number;
  avg_return_pct: number | null;
  avg_holding_seconds: number | null;
  avg_mfe_pct: number | null;
  avg_mae_pct: number | null;
}

export interface LearningReport {
  closed_trades: number;
  winners: LearningSide;
  losers: LearningSide;
  strategies: Record<string, LearningVerdict>;
  models: Record<string, LearningVerdict>;
  online_learning: { status: string; reason: string };
}

export interface LearningRequest {
  id: number;
  market_id: string;
  subject_kind: string;
  subject: string;
  action: string;
  status: string;
  created_at: string;
}

export interface OptimizationMetrics {
  trades: number;
  net_return: number;
  sharpe?: number | null;
  max_drawdown?: number;
  profit_factor?: number | null;
}

export interface OptimizationRun {
  id: number;
  market_id: string;
  symbol: string;
  adapter_id: string;
  timeframe: string;
  families: string[];
  status: string;
  progress: string[];
  decision: string | null;
  error: string | null;
  created_at: string;
  report: {
    selected_family?: string;
    selected_params?: Record<string, unknown>;
    reasons?: string[];
    final_test?: { candidate: OptimizationMetrics; baseline: OptimizationMetrics; cost_stress: OptimizationMetrics };
  } | null;
}

// --- V2.0.025: per-market screens, replay research, chart history -----------------
export interface AutoTrade {
  execution_mode?: PaperExecutionMode;
  entry_observed_at?: string | null;
  exit_observed_at?: string | null;
  id: number;
  market_id: string;
  account_id: number;
  symbol: string;
  direction: "long" | "short";
  strategy_id: string;
  entry_price: string;
  quantity: string;
  stop_price: string;
  take_price: string;
  opened_at: string;
  exit_price: string | null;
  exit_reason: string | null;
  closed_at: string | null;
  net_pnl: string | null;
  status: "open" | "closed";
}

export type PaperExecutionMode = "LIVE_QUOTE_PAPER" | "DELAYED_AUTO_PAPER";

export interface AutoWorkerStatus {
  execution_mode?: PaperExecutionMode;
  market_id: string;
  strategy: string;
  enabled: boolean;
  thread_alive: boolean;
  account_id: number | null;
  state: string;
  reason: string | null;
  last_price_at: string | null;
  last_signal: string | null;
  last_signal_at: string | null;
  ai_model: unknown;
  real_orders_allowed: false;
}

export interface AutoWorkerDetail {
  status: AutoWorkerStatus;
  blocker: string | null;
  trades: AutoTrade[];
  academy: {
    overall?: {
      trades: number;
      net_pnl?: string;
      win_rate?: number;
      profit_factor?: number | null;
      max_drawdown?: string;
    };
  };
}

export interface PaperPosition {
  symbol: string;
  quantity: string;
  avg_price: string;
  last_price?: string | null;
  mark_source?: string | null;
}

export interface ChartBar { t: string; o: string; h: string; l: string; c: string; v: string }

export interface InstrumentPage {
  market_id: string;
  adapter_id: string | null;
  currency: string;
  status: "HISTORICAL" | "UNAVAILABLE";
  items: { symbol: string; timeframes: string[] }[];
  next_cursor: string | null;
}

export interface InstrumentSelection {
  market_id: string;
  adapter_id: string;
  symbol: string;
  timeframe: string;
}

export interface CrossAssetResult {
  status: "HISTORICAL" | "UNAVAILABLE";
  observed_at: string;
  timeframe: string;
  method: string;
  source_a: Omit<InstrumentSelection, "timeframe">;
  source_b: Omit<InstrumentSelection, "timeframe">;
  observations: number;
  lag_observations: number;
  beta_a_vs_b: string | null;
  minimum_observations: number;
  correlation: number | null;
  reason: string | null;
}

export interface ArchiveCoverage {
  catalog: { state: string; bars: number | null; build_seconds: number | null } | null;
  markets: { market: string; venue: string; instruments: number; bars: number;
    first_opened: number | null; last_opened: number | null }[] | null;
}

export interface ChartData {
  attribution?: string | null;
  data_status?: "HISTORICAL" | "UNAVAILABLE";
  currency?: string;
  observed_at?: string;
  last_bar_at?: string | null;
  bar_age_seconds?: number | null;
  market_id: string;
  adapter_id: string;
  symbol: string;
  timeframe: string;
  bars: ChartBar[];
  price_kind: "HISTORY";
  execution_price_source: false;
}

export interface ReplayTrade {
  seq: number;
  entry_at: string;
  entry_price: string;
  quantity: string;
  exit_at: string | null;
  exit_price: string | null;
  exit_reason: string | null;
  commission: string;
  slippage: string;
  net_pnl: string | null;
  status: "open" | "closed";
}

export interface ReplayMetrics {
  closed_trades: number;
  win_rate: string | null;
  profit_factor: string | null;
  max_drawdown_pct: string;
  total_return_pct: string | null;
  sharpe: string | null;
  sortino: string | null;
  ratio_note?: string;
}

export interface ReplayRun {
  id: number;
  market_id: string;
  symbol: string;
  adapter_id: string;
  timeframe: string;
  currency: string;
  mode: "REPLAY";
  status: "completed" | "failed";
  error: string | null;
  created_at: string;
  counts_as_live_performance: false;
  metrics?: ReplayMetrics | null;
  data_quality?: string | null;
  report?: {
    metrics: ReplayMetrics;
    trades: ReplayTrade[];
    open_positions: ReplayTrade[];
    final_equity: string;
    net_pnl: string;
    input_sha256: string;
    first_bar: string | null;
    last_bar: string | null;
    equity_curve: [string, string][];
    data_quality: { status: string; gap_count: number; corporate_action_count: number };
  } | null;
}

export interface NotIntegratedTool { id: string; name: string; state: "NOT_INTEGRATED"; reason: string }

export interface DcfAssumptions {
  currency: string;
  base_free_cash_flow: string;
  annual_growth: string;
  discount_rate: string;
  terminal_growth: string;
  years: number;
  reference_enterprise_value: string | null;
}
export interface DcfResult {
  source: "operator_assumptions";
  enterprise_value: string;
  currency: string;
  implied_annual_growth: string | null;
  reference_enterprise_value: string | null;
  sensitivity: { discount_rate: string; terminal_growth: string; enterprise_value: string | null }[];
}

export type ObservationSources = {
  binance_futures: { configured: boolean; stream: { state: string } };
  bealod_solana: { configured: boolean };
};
export type BinanceQuote = {
  symbol: string; price: string; currency: string; observed_at: string; source_id: string;
};
export type SolanaPools = {
  mint: string; pools: { pair_address: string; price_usd: string | null; liquidity_usd: string | null;
    retrieved_at: string; source_id: string }[];
};
export type BealodCandidates = { enabled: false; reason: string } | { enabled: true; candidates: {
  mint: string; pair_address: string; dex_id: string | null; symbol: string | null;
  liquidity_usd: string | null; volume_h24_usd: string | null; status: string; checked_at: string | null;
  mint_authority: string | null; freeze_authority: string | null; round_trip_loss: string | null;
  risky_extensions: string[]; reasons: string[]; unverified: string[];
}[] };

export interface TechnicalScan extends Omit<InstrumentPage, "items"> {
  profile: string;
  timeframe: string;
  observed_at: string;
  source_universe_page_size: number;
  unreadable_series: number;
  items: { symbol: string; sample_rows: number; last_bar_at: string; reasons: string[];
    metrics: Record<string, string | null> }[];
}

export interface PaperFillPage {
  account_id: number;
  market_id: string;
  currency: string;
  mode: "PAPER_LEDGER";
  items: { id: number; symbol: string; side: string; quantity: string; price: string;
    fee: string; realized_pnl: string; price_source: string; filled_at: string }[];
  next_cursor: { at: string; id: number } | null;
}

export interface AcademyFeedback {
  live_paper: { id: number; market_id: string; symbol: string; net_pnl: string | null;
    strategy_id: string; execution_mode: string; fixture: number }[];
  delayed_paper?: AcademyFeedback["live_paper"];
  replay: { id: number; market_id: string; symbol: string; net_pnl: string | null;
    strategy_id: string; execution_mode: "REPLAY"; data_source: string }[];
}

export type NewsRegion = "tr" | "europe" | "us" | "binance_usdm" | "solana";
export interface NewsFeed {
  observed_at: string;
  execution_allowed: false;
  operator_snapshot_status: TerminalOverview["news"]["status"];
  sources: { id: string; publisher: string; region: NewsRegion; status: "ready" | "stale" | "unavailable" | "not_approved"; fetched_at: string | null }[];
  items: {
    title: string;
    url: string;
    publisher: string;
    published_at: string | null;
    published_on: string;
    region: NewsRegion | null;
    event_kind: "rates" | "liquidity" | "economic_data" | "announcement";
    source_state: "ready" | "stale" | "local_snapshot";
    strategy_impact?: { market_id: string; strategy_id: string; summary: string; evaluated_at: string };
  }[];
}
