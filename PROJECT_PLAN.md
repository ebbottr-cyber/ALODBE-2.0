# ALODBE 2.0 — Proje Planı

## Aşama 1 — FOUNDATION V2.0.001 (bu teslimat)

| # | Kapsam | Durum |
|---|---|---|
| 1 | Klasör mimarisi | Tamam |
| 2 | Backend (FastAPI, :8710) + Frontend (React/TS/Vite PWA) başlangıcı | Tamam, testli |
| 3 | 6 piyasa için bağımsız motor sözleşmeleri | Tamam, testli (veri adaptörü bağlı değil) |
| 4 | Merkezi risk yönetimi + kill switch | Tamam, testli |
| 5 | Paper trading defteri | Tamam, testli (yalnızca market emir) |
| 6 | Veri kaynağı ortak arayüzü | Tamam; tek somut adaptör: yerel CSV |
| 7 | AI model kayıt ve eğitim altyapısı | Altyapı tamam, testli; ML adaptörleri yok |
| 8 | Sistem sağlık API'si | Tamam, testli |
| 9 | README, AGENTS, CLAUDE, PROJECT_PLAN, .gitignore | Tamam |
| 10 | Otomatik test altyapısı (pytest, vitest, CI) | Tamam |

### Bilinen eksikler (bilerek bu aşamaya alınmadı)

* **Canlı/ücretsiz piyasa veri adaptörü yok.** Binance public REST, Solana RPC/DEX,
  BIST/NASDAQ/NYSE/XETRA için ücretsiz kaynaklar sonraki aşamada. Bu yüzden tüm motorlar
  `no_data_source` durumundadır.
* **Paper değerleme** son dolum fiyatıyla yapılır; canlı mark fiyatı yok.
* **Limit/stop emirleri yok**; yalnızca market emir (fiyat çağıran tarafından verilir,
  `price_source` zorunlu).
* **Borsa tatil takvimleri yok**; yalnızca hafta içi normal seans saatleri kontrol edilir.
  Açılış/kapanış müzayedeleri ve yarım günler modellenmedi.
* **Futures** nakit-defter modeliyle simüle edilir: funding, likidasyon, marj kademeleri yok.
* **BEALOD**: kayma (slippage), likidite havuzu, DEX ücreti modeli yok.
* **AI Academy**: 7 entegrasyonun hiçbirinde gerçek train/predict adaptörü yok; hepsi
  `not_installed` veya `installed_adapter_pending` görünür ve eğitim isteği 409 döner.
* **AI ofis köprüsü**: yalnızca sözleşme; taşıma katmanı yok (`not_connected`).
* **Kimlik doğrulama yok**: backend varsayılan olarak yalnızca `127.0.0.1` dinler.
  VPS'te dışa açmadan önce auth + TLS reverse proxy gerekir.
* Windows Server 2022 üzerinde fiilen çalıştırılmadı; CI matrisi Windows'ta backend testlerini
  koşacak şekilde ayarlandı (ilk push'ta doğrulanacak).

## Aşama 2 — önerilen (kullanıcı onayı olmadan başlanmaz)

1. Ücretsiz veri adaptörleri (önce Binance Futures public REST/WebSocket, sonra diğerleri).
2. Canlı mark fiyatı ile paper değerleme, limit/stop emirler.
3. Borsa takvimleri (BIST, NYSE/NASDAQ, XETRA).
4. İlk gerçek AI adaptörü (öneri: LightGBM veya River) + gerçek veriyle değerlendirme.
5. VectorBT backtest adaptörü.
6. Kimlik doğrulama, Windows servis kurulumu (VPS kurulumu ayrı onayla).
7. Mevcut AI ofisin `DecisionSupportBridge` ile bağlanması.


### V2.0.002-A — güvenli fiyat ve risk altyapısı (inceleme dalı)

- Risk limitleri, kill switch ve hesap anlık görüntüsü aynı SQLite yazma işlemi içinde okunur.
- Yön değiştiren pozisyon, daha küçük olsa bile yeni risk olarak kontrol edilir.
- Paper API fiyat ve kaynak alanlarını yalnızca beklenen değer olarak kabul eder.
  Gerçekleşme fiyatı sunucu tarafındaki kayıtlı fiyat sağlayıcısından gelir.
- Sağlayıcı yoksa, fiyat eski/gelecek zamanlıysa, sembol/piyasa/yön eşleşmiyorsa
  veya gözlenen likidite yetersizse işlem engellenir. Azami fiyat yaşı 15 saniye.
- Binance USD-M public book ticker için salt-okunur sağlayıcı eklendi.
  Alışta ask, satışta bid kullanır; API anahtarı, imza ve gerçek emir yolu yoktur.
  Kaynak: https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Symbol-Order-Book-Ticker
- Sağlayıcı varsayılan olarak kayıtlı değildir. Kaynak kullanım izni, canlı bağlantı,
  sembol/kontrat filtreleri ve kimlik doğrulama henüz doğrulanmadı. Ağ testi yapılmadı.
- Eski muhasebe testleri sadece özel _record_order simülasyon metodunu kullanır;
  runtime kodu place_order ve doğrulanmış sunucu fiyatı kullanmalıdır.
- Canlı değerleme, futures marj/funding/likidasyon, Solana/hisse adaptörleri,
  idempotency ve authentication bu alt aşamada tamamlanmamıştır.

Bu bir geliştirme taslağıdır; CI sonuçları ayrıca doğrulanır.
VPS kurulumu yapılmaz; gerçek emirler yasak kalır.


### V2.0.002-B — offline history migration

- Six market-specific V131 snapshot adapters; USD-M excludes COIN-M.
- Explicit read-only SQLite backup command, schema and integrity checks, no overwrite.
- Market-specific CSV directories and Academy dataset market validation.
- Market API and UI distinguish history availability from execution quote configuration.
- See [V131 history migration](docs/V131_HISTORY.md).
- This code has not migrated the real VPS database. Source authorization, live
  Binance activation, live Solana/equities providers, authentication, exchange
  filters, funding/margin/liquidation and mark-to-market risk are still pending.


### V2.0.002-C — authentication and read-only crypto observation

- Mandatory single-operator bearer secret (32-128 URL-safe characters), loopback-only
  bind, constant-time comparison and no-store API responses. Only basic liveness
  is public. Anonymous Swagger/OpenAPI is disabled.
- PWA login/logout; token stays in browser memory, never URL or local storage.
- Explicit opt-in Binance USD-M order-book observations and DEX Screener Solana
  pool observations; no provider registered in the execution registry.
- Solana USD prices and SOL prices are separate; SOL price only for verified WSOL
  quote mint. Retrieved time is not a verified exchange event timestamp.
- API references: https://docs.dexscreener.com/api/reference and Binance USD-M
  market-data documentation. Terms/authorization and network tests remain pending.
- Test data is fixture-only. No source enabled, old service changed, database
  migrated or VPS deployed. Live equities updates and execution model remain pending.
- Authentication is single-operator, not multi-user RBAC; TLS reverse proxy,
  rate limits, secret rotation procedure and deployment validation remain required.


### Binance strategy decision — ETRE, not FreqAI

- Remove FreqAI/Freqtrade from the new Academy catalog and dependency guidance.
- Reuse the existing ETRE_LEVERAGED_TREND Binance USD-M paper engine; retain the
  exact strategy rules and parameters from the verified legacy source package,
  rather than rewriting a lookalike or transferring the whole legacy application.
- Source package: Alodbe-Unified-Panel-bbb9d3c.zip; legacy branch
  integration/etre-dual-engine-20261214; upstream ETRE commit
  64403d68fee702d32a6a938fdfa5efd4fe444e5a.
- Source files: backend/app/strategy/etre_trend.py,
  backend/app/paper/etre_paper.py, backend/app/etre_worker.py.
- Existing source supports two venues, but only Binance USD-M is in scope.
  Preserve GPL notices and keep ETRE isolated from the new proprietary core.
  Do not launch another worker or share its writable database with ALODBE.
- Preserve funding, fee, slippage, liquidation/stop and entry deduplication
  semantics; reconcile paper history and verify the global risk boundary before
  activation. No real orders, no VPS changes, no Hyperliquid integration.
- The exact deployed worker settings and P/L must be independently reconciled.
  A reported one-day profit is not evidence of repeatable performance.
- Worker integration is pending, not ready. The other seven Academy tools and
  five market engines remain unchanged.

- ETRE status observation bridge now implemented (not execution control).
  `ALODBE_ETRE_STATUS_FILE` is optional; authenticated Binance market card reports
  only the Binance account. Missing/stale/invalid reports are not treated as ready.
  The generic Binance Paper order API is blocked to avoid duplicate execution.
  Central risk synchronization, source identity attestation and runtime testing
  must precede operational integration.


### V2.0.003-A — ETRE runtime boundary and audit

- Verified legacy worker contract against Alodbe-Unified-Panel-bbb9d3c.zip:
  the worker replaces status.json approximately every three seconds, and its
  Binance snapshot includes last_cycle, entry_enabled, killed, blocks and
  summary. The legacy worker remains unmodified.
- Windows status reads share delete access so the worker can atomically publish
  a replacement. Report freshness (20 seconds) and cycle freshness (90 seconds)
  are checked independently. A fresh report is not independent identity proof.
- Binance generic orders are blocked at both API and public ledger boundaries.
  ALODBE's internal kill switch and risk limits do NOT control external ETRE;
  the API and UI expose this boundary, and reject Binance limit updates.
- Explicit read-only audit:
  `python -m alodbe.markets.etre_audit --runtime <existing ETRE runtime directory>`
  compares the report to its original SQLite Binance account, balance events,
  open-position count and locked margin. Concurrent changes or mismatches block
  reconciliation. Daily realized cash flow includes fees/funding; daily equity
  change remains unknown without an actual UTC opening valuation. Market marks
  are not independently verified. This is not trade authorization.
- No deployment or worker launch. No real orders. Source package defaults are
  not proof of the live configuration. Full runtime risk integration remains open.

### V2.0.002-D — historical updates and data center

- Incremental local equity imports for BIST, NASDAQ, NYSE and XETRA into the new
  application's database, with dry-run by default and immutable provenance.
- Bounded CSV imports, no conflicting overwrites, candle structure/closure
  checks, conservative gap candidates and Academy dataset quality gates.
- Authenticated Data Center panel shows sampled data quality. No holiday
  calendar or automatic online stock downloads yet.


### V2.0.003-B — BEALOD observation strategy position limit

- User-selected maximum: 5 simultaneous open positions for the BEALOD paper
  account (previous legacy limit: 2). Lower operator limits remain valid.
- The central risk layer rejects a sixth distinct open position even if a
  larger limit is supplied. This does not limit closing an existing position.
- Existing 100 USD reference entry budget and SMA 3/5, take-profit, stop-loss,
  fee, slippage and observation freshness parameters remain unchanged.
- Observation-based signals are not executable quotes. No live or automatic
  paper fills have been enabled. Other market limits are unchanged.


### V2.0.003-B — persistent BEALOD shadow observation service

- Explicit mint, pool and quote-mint watchlist, maximum ten watched mints.
- Opt-in single background thread within the existing backend; disabled by
  default and requires a configured Solana observation source and watchlist.
- Database-reserved polling: one attempt per ten seconds overall and per-mint
  cooldown of 60 seconds. Last 24 hours of observation data retained while scanning.
- Causal SMA 3/5 excludes the newest sample from signal inputs; requires at least
  six observations and rejects mixed pools, stale or irregular samples.
- Failed or missing latest observations produce HOLD, not cached entry approval.
- Read-only authenticated market status API and terminal market card.
- Five-position risk cap remains enforced. No execution quotes, automatic fills,
  on-chain transactions or USD-to-SOL conversion are implemented by this service.
- Source permission and real network/runtime validation are still pending.


### V2.0.003-C — BEALOD size-quote-gated paper cycle

- New BEALOD paper accounts are USD-denominated, matching the legacy 100 USD
  entry budget. Existing SOL accounts are not converted or overwritten;
  currency mismatch requires explicit reconciliation.
- The dedicated cycle uses a trusted exact-size, pool-specific quote provider,
  NOT DEX Screener observation prices. Buys reserve at most 100 USD including
  simulated 0.3% fees and 0.5% adverse slippage. Exits manage the full position
  using a fresh size quote and +8% / -5% thresholds or a fresh flat signal.
- Central risk checks run inside the same transaction as the fill; five open
  positions per selected account remain the upper bound. Duplicate entry
  signals and quote references are blocked. Quote references, raw prices,
  pool identities and reasons are persisted alongside paper orders.
- Generic Solana orders are refused at the API and ledger boundaries.
- The new cycle is callable for controlled testing; it is NOT scheduled by the
  application. No approved size-quote provider is configured. Tests use
  deterministic offline fixtures, not executable live market data. Actual
  automatic paper execution and source validation remain blocked.
- No wallet or real exchange transaction is implemented. No existing VPS
  process or ledger was modified.


### V2.0.004-A — equity strategy research baseline

- BIST, NASDAQ, NYSE and XETRA share a causal SMA20/50 long-or-flat baseline,
  with separate market identities, local data adapters and TRY/USD/EUR accounting.
  This is a deliberately simple research baseline, not an approved optimized strategy.
- Daily closed candles only; minimum 51 observations, bounded sample of up to
  5,000 bars. Historical fills are simulated at the next eligible observed open
  after the signal bar's conservative 24-hour close boundary, with operator-entered
  capital, entry budget, fees and slippage. Whole shares only; no borrowing or shorts.
- Results include dataset SHA-256, historical bias, costs, close-mark equity,
  return, drawdown, and recent simulated transactions. No paper ledger writes.
- Authenticated research endpoint and separate Hisse Araştırma terminal tab.
- Dataset completeness, holiday calendar, corporate action/price adjustment
  policy and execution-size liquidity remain unverified. No automated trading,
  real returns, or live signals are claimed. Independent out-of-sample evaluation
  and real data migration are required before a strategy can be promoted.
- Other markets, existing VPS services and live-order safeguards unchanged.


### V2.0.005-A — LightGBM and River research training

- Actual optional CPU research adapters for LightGBM (60 boosting rounds,
  one training thread) and River (online logistic regression with scaler).
  Initial scope: single equity instrument, daily closed bars, 261–10,000
  input bars. Fixed parameters only, no expensive search.
- Causal features and next-observed-close direction labels. Chronological
  60/20/20 train/validation/test split with purged boundary rows. River updates
  only on training observations; validation and test do not update the model.
- Dataset digest, library version, sample counts, accuracy, balanced accuracy,
  Brier loss, and majority baseline recorded. Baseline PASS is diagnostic only;
  it is not performance or trading authorization.
- One queued/running training job allowed in the local database. Previous model
  metrics are cleared before retraining and on failure. A failed baseline
  remains a completed research evaluation, not a failed software operation.
- Both adapters expose TRAIN only. No serialized predictor, live online update,
  automatic signal execution or model promotion implemented. Library presence
  does not prove a model has been trained. Corporate-action and source-coverage
  verification, walk-forward economics and out-of-sample promotion are pending.
- CI tests use deterministic synthetic fixtures, explicitly not market data.
  Optional library training tests are required after installing ML extras.
  Actual historical-data training and VPS RAM measurements remain pending.
- FreqAI remains removed; ETRE and BEALOD execution boundaries unchanged.


### V2.0.005-B — persistent research snapshots and Academy controls

- LightGBM native model text and River frozen scaler/linear coefficients
  are stored as non-pickle research snapshots in the new SQLite database.
  Each training job retains its own payload, SHA-256 and byte count.
  River snapshot is for frozen evaluation only, not resumable online training.
- A successful job, model metrics and snapshot commit together; failure
  updates job/model together. The artifact metadata endpoint recalculates
  integrity and does not expose raw model contents.
- Academy UI registers model versions, submits a bounded local daily equity
  training job, shows recent job metrics and explicitly verifies artifact integrity.
- No model activation, prediction endpoint, live online updates, automatic
  execution or model import/deserialization from user files. A baseline pass
  remains a diagnostic result. Actual historical training and resource
  measurements on the VPS are pending. Interrupted-job recovery requires
  further work. Qlib is not yet implemented.
- CI installs real LightGBM/River packages and requires library tests on both
  Windows and Ubuntu. Fixture snapshot round-trip and corruption tests added.


### V2.0.006-A — Qlib research training

- Use Microsoft Qlib 0.9.7's DataHandlerLP, DatasetH and LinearModel (ridge,
  alpha 0.01, intercept, no validation fitting). Convert only the selected
  local equity data's purged chronological partitions into a Qlib in-memory
  frame. Check exact row timestamps and feature schema for each partition.
  No qlib.init, remote datasets, calendar downloads, MLflow runs or global
  data provider configuration are required by this adapter.
- Same bounded daily feature schema, split and baseline comparison as
  LightGBM/River. Clip ridge regression scores to [0,1] for direction
  classification and squared-error evaluation; these are NOT calibrated
  probabilities. Qlib is a distinct simple research baseline, not proof of
  superior performance or the full Qlib factor/backtesting pipeline.
- Store frozen coefficients and intercept as a checksummed JSON research
  snapshot. No pickle, artifact loading in the trading runtime, prediction API
  or automatic execution. Academy exposes the TRAIN operation only.
- Optional dependencies: pyqlib 0.9.7 (official CPython 3.12 Windows/Linux
  wheels), pandas 2.x, scikit-learn and threadpoolctl. Dedicated CI virtual
  environment tests the actual Qlib library and snapshot score reproduction.
  Restrict numerical fit/predict thread pools to one thread; actual VPS
  memory and dependency compatibility still require measured validation.
- Source API references:
  https://github.com/microsoft/qlib/blob/v0.9.7/qlib/data/dataset/handler.py
  https://github.com/microsoft/qlib/blob/v0.9.7/qlib/contrib/model/linear.py
  https://pypi.org/project/pyqlib/0.9.7/
- No old service changes, no actual market-data training, no model promotion
  or real orders. FreqAI remains removed; ETRE and BEALOD stay unchanged.


### V2.0.007-A — PyTorch and reinforcement learning research

- PyTorch CPU classifier: six causal daily features, one 16-unit hidden
  layer, 32 full-batch Adam epochs, fixed seed and one intra-op thread.
  Normalization is fitted on training rows only, with a bounded feature
  transform. Validation/test remain frozen and use existing baseline metrics.
- Gymnasium long/cash environment and real Stable-Baselines3 PPO training:
  single environment, 2,048 steps, 16/16 policy network, CPU, seed 42.
  Observations use only completed-bar features and current position state.
  Actions change exposure at the next observed open; mark at its close.
  Fixed research costs: 10 bp fee, 20 bp adverse slippage per transition.
- RL results use separate holdout portfolio metrics (return, drawdown,
  transitions, cash and always-long reference). Diagnostic baseline gate
  requires beating both references on validation and test. Fractional
  all-capital exposure is a normalized research assumption, not the live
  position-size policy. No forced final liquidation; no verified liquidity,
  holiday calendar or corporate actions.
- Both store numeric JSON weights and training-only scaling metadata using
  the existing atomic artifact checksum contract; no pickle or live loader.
  Tests check actual model score/policy reproduction and causal environment
  accounting. All data in CI is artificial fixture data.
- Optional CPU wheel environment in Windows/Ubuntu CI, with actual PyTorch
  and SB3 tests required. A single training job remains enforced by the
  database. VPS aggregate memory and long-running worker isolation still
  require measured validation. No actual market training or execution
  promotion; no changes to ETRE, BEALOD or old services.
- API references: https://pytorch.org/get-started/previous-versions/,
  https://gymnasium.farama.org/api/env/,
  https://stable-baselines3.readthedocs.io/en/master/modules/ppo.html.


### V2.0.008-A — VectorBT and NautilusTrader historical replay

- Use the full causal SMA20/50 reference order plan (not only the last 50
  display rows) and observed daily opens. VectorBT 0.28.1 replays fixed
  whole-share orders with configured fees and slippage; NautilusTrader
  1.221.0 runs a separate backtest-only simulated exchange and strategy.
- Nautilus daily-open quote ticks are modeled inputs, not historical
  bid/ask or depth. Synthetic spread reflects configured slippage; assumed
  depth covers the planned quantity. Six-decimal price and two-decimal
  currency assumptions are explicit. No actual exchange tick size, market
  liquidity, calendar or corporate-action verification is claimed.
- Report actual simulator fills and recompute close-mark equity from them
  with Decimal. Compare index, side, quantity, price and fees to the full
  reference order plan; report missing/rejected fills or mismatches rather
  than silently replacing them with expected fills. VectorBT native equity
  is also checked. Nautilus native account equity is not yet independently
  reconciled. This is execution-arithmetic research, not an independent
  strategy selection or a market microstructure validation.
- Each optional replay runs in one isolated child process, bounded to
  5,000 bars, 4 MiB input and 180 seconds; one replay at a time within
  the backend process. Concurrency with Academy training and total VPS RAM
  still require a shared measured resource guard before deployment.
- Existing authenticated Hisse Araştırma screen exposes native/optional
  backtest engines. Both integrations advertise BACKTEST only; no training,
  live clients, wallet, real orders, paper ledger changes or auto execution.
- CI uses artificial fixture data and separate Python environments for
  actual engine tests on Windows 2022 and Ubuntu. Pin Python 3.12 compatible
  releases; optional VectorBT community license (Commons Clause) requires
  review before commercial redistribution. No new external data source.
- API references: https://vectorbt.dev/api/portfolio/base/,
  https://pypi.org/project/vectorbt/0.28.1/,
  https://pypi.org/project/nautilus-trader/1.221.0/.


### V2.0.009-A — existing office read-only coordination boundary

- Do not create or modify an AI Office, launch another LLM, change a scheduled
  task, or guess agent routes. Existing Minimal AI Office source branch could
  not be retrieved (404); live endpoint identity and agent/auth contracts
  remain unverified.
- Opt-in fixed-loopback HTTPS GET /api/health with explicitly configured port
  and trusted CA file; require certificate validation for 127.0.0.1. No
  redirects, cookies, credentials, unverified TLS or external network target.
  Bounded response, three-second socket timeout, cached checks at most every
  15 seconds, stale after 30 seconds. Match the previously documented health
  shape only; health_reachable is NOT verified agent connectivity.
- Authenticated GET /api/office/status for operator; separate optional
  ALODBE_OFFICE_READ_TOKEN grants GET /api/office/snapshot only, not operator
  authentication, risk changes, training, paper orders or any other API.
- Snapshot reports six market states, internal account counts, internal risk
  limits, and Academy job/integration statuses. Binance ETRE risk is explicitly
  external; no account names, balances, holdings, secrets or personal tasks.
  Snapshot read by office is not yet verified; no automatic decisions.
- UI exposes health report and snapshot in AI Office tab on existing port.
  Default remains not_connected. Agent-level status, task coordination and
  proposal exchange require source verification and separate runtime tests.
- Tests use controlled fixture health responses; real office TLS and the
  existing runtime are not exercised. No new LLM or VPS service changes.
- V2.0.008 follow-up: pin Plotly 5.24.1 for VectorBT 0.28.1 import compatibility.


### V2.0.010-A — unified terminal overview

- Default authenticated home uses one /api/dashboard request per 15 seconds.
  Desktop sidebar, mobile top-left expandable menu, and separate Hisse
  Araştırma, Paper, Data Center, AI Academy, AI Office, Risk and System views.
  Existing PWA API no-cache and memory-only operator authentication retained.
- Internal Paper accounting read in one SQLite read transaction. Decimal
  equity, cash, open positions and cumulative P/L relative to initial cash,
  grouped by actual currency, using last-fill marks only. No FX conversion
  or invented live or daily valuation. Display up to 100 open positions;
  totals cover all internal positions. External ETRE report is displayed
  separately, never added to internal totals. Reports across subsystems
  are not an atomic cross-service snapshot.
- AI health is integration availability and job counts, not inferred model
  performance. ETRE, BEALOD and office show actual reported status and
  explicit execution/verification boundaries.
- Local news file: var/news-snapshot.json (operator-supplied only). Schema
  alodbe.news_snapshot.v1 with source, permission_ref, updated_at (aware ISO
  timestamp), items containing title, publisher, HTTPS url, published_at.
  Maximum 256 KiB/50 input rows, 20 display items, snapshot at most 30 minutes
  old, articles at most 3 days old at snapshot time. Invalid or stale inputs
  display no articles. Permission reference is not independent authorization
  verification. No automatic news collector or live price feed is installed.
- API authentication, currency accounting, news validity, empty states,
  navigation and no fabricated data tests added. Browser/device visual QA and
  actual runtime data, automatic news and current valuation remain pending.
- Plotly-pinned VectorBT and Nautilus CI passed both Windows and Ubuntu in
  run 49490841104. No VPS changes or real order activation.


### V2.0.011-A — resource admission and terminal polling stability

- Shared ResearchGate in the service container serializes Academy training
  (reserved before queueing) and native/external equity research requests.
  Recheck measured host RAM before model training or external replay; refuse
  unknown memory measurements, insufficient headroom, or a busy slot.
  Release the owned lease on completion/error, and allow accepted queued
  work to finish on orderly shutdown instead of silently canceling it.
- Read actual Windows physical memory with GlobalMemoryStatusEx or Linux
  MemTotal/MemAvailable. Defaults: 2,048 MiB minimum available, used memory
  strictly below 85 percent. Operator-configurable conservative admission
  thresholds, not an allocation or hard RAM ceiling. No process termination,
  no control of other services, no change to the office's resource budget.
  Guard scope is one backend process; no cross-process memory reservation,
  continuous RAM enforcement, cgroup awareness or peak RSS measurement.
- Operator health/dashboard expose measured memory, admission reason and
  active workload. External replay subprocess does not inherit ALODBE_ env
  settings (including both access tokens). Other environment variables are
  not covered by this filtering.
- Mounted-panel polling schedules the next automatic request after the
  previous finishes, coalesces manual refreshes, and skips automatic
  requests while the browser document is hidden. It ignores results after
  unmount; it does not abort network requests already in flight.
- Tests use deterministic memory samples for admission logic and a separate
  real OS probe. Verify shared slot in both directions, rejection without
  a queued job, memory deterioration, owned release, shutdown, read-only
  health, and slow/hidden browser polling. Actual VPS memory/load and
  single-instance deployment verification remain pending.
- V2.0.010 terminal CI passed Windows, Ubuntu and frontend in run
  49492395693. Current resource changes require their own CI verification.
  Local pre-commit test_all.sh was not run in this connector workflow.
- Deployment blockers: port ownership and clean isolated install, legacy
  archive validation and migration, real source permission/readiness,
  ETRE ledger/central risk reconciliation, BEALOD size-quote provider and
  scheduled execution, equity execution-price adapters, actual historical
  model training and promotion, verified office agent contract, current
  portfolio valuation and news collection. Do not claim all six automated
  paper bots operational from CI success or stage numbers.


### V2.0.012-A — Windows deployment candidate

- Build a source and precompiled PWA ZIP from the exact tested SHA-256 Git
  commit; include a per-file hash manifest, ZIP checksum and commit reference.
  No runtime databases, virtual environments, model weights or secrets
  bundled. These integrity hashes are not publisher signatures.
- Fresh dedicated Windows Python 3.12 install, default loopback port 8710,
  refuse existing root/occupied port/reparse paths. Explicit alternate port
  allowed only for parallel validation. New current-user DPAPI operator
  token; strip inherited ALODBE_ configuration before child commands.
- Separate core/full profiles; full installs all seven research libraries in
  one venv with CPU PyTorch. Dependencies downloaded from public package
  repositories, not an offline package or an exact complete lockfile.
  No silent fallback. Optional explicit V131 read-only snapshot and ETRE
  status report; do not copy legacy trading accounts or change old services.
- Authenticated HTTP smoke test against the new database and built UI,
  no invented positions, real orders false, graceful test-server shutdown.
  Only create READY receipt after successful smoke. Manual foreground start
  and local credential retrieval; no scheduled task, firewall, proxy,
  background service or remote-access change. Failure preserves the new
  directory, never rolls back by deleting old data.
- Windows CI exercises package hash and occupied-port rejection, fresh full
  installation, inherited environment isolation, read-only fixture backup,
  no-overwrite refusal, DPAPI retrieval, and actual combined ML/simulator
  library tests. Upload artifact only after existing CI and deployment job
  succeed. Real VPS install, dependency coexistence on the VPS and sustained
  resource measurements remain unverified.
- Prior V2.0.011 CI passed all three jobs in run 49493715211. V2.0.012
  changes are not yet independently verified. Local pre-commit
  test_all.sh was not run in this connector workflow.
- All acceptance blockers in V2.0.011-A remain. A successful ZIP build or
  install does not constitute six working automatic paper bots.

### V2.0.013 — stabilization of audit findings (local, not yet CI-verified)

- P0: repaired `scripts/test_windows_package.ps1` (unterminated regex and a
  duplicated block). Every `.ps1` is now parsed in CI on Ubuntu and Windows.
  `test_all.ps1` stops on the first failing native command.
- Training: interrupted jobs are failed at startup (`interrupted_by_restart`),
  catalog integrations train in a child process with a wall-clock and a peak
  memory cap and are stopped under host-memory emergency. Simulation workers
  use the same runner. A trained model is never retrained in place.
- Model promotion: a measured gate (baseline gate, artifact integrity, exact
  binomial test p < 0.05 on held-out test rows) plus an exact operator
  confirmation phrase; history and rollback. Training never promotes.
  A champion authorizes no orders.
- Central risk: reduce/close orders are never blocked by kill switch, market
  stop or order-size cap; daily loss uses marked equity versus the day-start
  observation; drawdown, market-wide exposure and stale-mark limits; BEALOD at
  most five open positions across all accounts, counted in the write
  transaction (tested with concurrent orders).
- Installer: operator-approved observation sources, BEALOD watchlist and AI
  Office link (DPAPI read token via hidden prompt/stdin), `configure` and
  read-only `verify` commands, exact hash-pinned full-profile lock file.
- V131: byte-level working copy; source never opened by SQLite; before/after
  hash report, duplicates and per-market counts.
- Security headers (CSP, frame, nosniff, referrer) on every response.
- Dashboard: honest per-market automatic Paper status with blockers.
- Not done here: automatic Paper schedulers for any market, quote providers,
  ETRE central-risk link, holiday calendars. Windows install, the combined
  217-package environment and VPS measurements are verified only by the
  Windows CI job/VPS, which have not run for this change.

### V2.0.014 — automatic Paper execution and central risk (local, not yet CI-verified)

- Per-market automatic Paper workers with operator activation, heartbeat,
  idempotent client keys, restart reconciliation, SL/TP/signal exits, fees,
  spread, slippage, Binance funding and Academy feedback (fixture runs
  labelled and excluded from metrics).
- Sources: ETRE signal file contract, BEALOD Jupiter sized quotes with slot
  time, licensed operator equity quote files; exchange calendars 2026–2027
  (not verified against official notices; fail-closed outside coverage).
- Risk: persisted day-start equity, per-market mark age, side-correct marks,
  exposure across accounts, post-fee daily loss and drawdown.
- Training recovery with owner identity/heartbeat; Windows Job Object limit.
  Stable binomial p-value; explicit promotion chain with integrity check.
- V131 snapshot publish is crash-safe (pending report, recovery).
- Build-dependency hash lock (setuptools) and no build isolation.
- Read-only VPS preflight script.
- Open: real sources (ETRE contract publication, Jupiter/RPC approval,
  licensed equity feed) and AI inference are not connected; Windows CI and VPS
  runtime have not run for this change.

### V2.0.015 — automatic Paper activation candidate (local, not yet CI/VPS-verified)

- Dashboard: derived V131 catalog (no full scans of the 8.5M-bar snapshot) and a
  non-blocking AI Office probe. Measured locally on a synthetic 8.5M-bar copy:
  `/api/dashboard` median 1,850 ms → 24 ms. Not measured on the VPS.
- Data engine: candle store (migration 9), incremental closed-bar sync, gaps,
  dedupe, OHLCV validation, rate limit, persisted exponential backoff, health.
- Binance: `ALODBE_TREND_V1` (separately named, not ETRE) on closed USD-M klines,
  liquidation-aware leverage. Original ETRE source not available: not integrated.
- BEALOD: scanner, mint/Token-2022 checks, dynamic watchlist, SOL-pool two-leg
  sized quotes. Real DexScreener/Jupiter/RPC calls not run from CI.
- Equities: V131 warmup and universe report; no licensed free quote source found,
  so equity auto Paper stays BLOCKED.
- Windows: in-place `update` (manifest + installed identity check, backup,
  migration, ledger/V131 preservation checks, rollback), operator config v3,
  `ALODBE-V2.0.015-AutoPaper-Update.zip` built and update-tested by Windows CI.
- Open: VPS run, real source connectivity, AI inference; verdict RELEASE_BLOCKED.

### V2.0.020–V2.0.023 — Academy, learning, optimization (local, not yet CI/VPS-verified)

- V2.0.020: existing Academy reused (registry, chronological/purged splits, champion/
  challenger, rollback, single RAM-gated research slot). XGBoost, FreqAI and Optuna
  are not added (FreqAI is excluded by project rule; new packages would change the
  hash-locked Windows dependency set). No training checkpoint/resume.
- V2.0.021: trailing stop, MFE/MAE, signal score, risk per trade (migration 10);
  activation refused unless preflight passes.
- V2.0.022: learning analysis and advice-only retrain/quarantine requests (migration 11).
  Online (River) learning not connected: no live inference, so no per-trade features.
- V2.0.023: walk-forward optimizer (migration 12) under the shared research gate.
  Multi-timeframe and ML-ensemble families not evaluated. Short side not evaluated.
- Not done: per-market price charts and per-market model/strategy screens; CPU usage.


### V2.0.025 — market data recovery, replay research, market screens

- Audit of the 10 V2.0.025 commits. Fixed: websocket-client's `WebSocket` is not a
  context manager, so the stream never connected (the broad `except` hid it) and
  each attempt leaked a socket; WS and REST shared one source id and the REST
  approval silently enabled the stream. Now: separate `binance_usdm_book_ticker_ws`
  source and `ALODBE_BINANCE_STREAM_APPROVED`, explicit close, `stop()` closes the live
  socket, recv timeouts keep the session, 418/429 handshake pause (>= 600 s or
  Retry-After), freshness metrics in `/api/data/observations`.
- BEALOD: GeckoTerminal needs `ALODBE_BEALOD_GECKO_APPROVED` (separate from DEX
  Screener), per-source health and 403/418/429 pause, pool dedupe, malformed payloads
  counted; the round trip is quoted at the real paper trade size (USD 100); every
  filter threshold unchanged.
- Equity REPLAY (migration 13: `replay_runs`, `replay_trades`, Academy V2 columns):
  live-worker risk sizing, next-open fills, stops/take/trailing, daily-loss and
  drawdown guards, metrics, gap/corporate-action flags, input hash. Never touches the
  paper ledger; never counted as live performance.
- Operator config v4 (both new sources off on upgrade); `backup` / `rollback` commands
  and `stop_windows.ps1`, `backup_windows.ps1`, `rollback_windows.ps1`.
- Panel: requested menu, per-market screens (history chart with SMA20/50, volume,
  trade markers; positions; trades; risk; start/stop), Replay ve Backtest, AI Modelleri
  (XGBoost and FreqAI listed as NOT_INTEGRATED).
- Open: real-connection checks (NOT_RUN), equity live quote feeds (BLOCKED), VPS run.
