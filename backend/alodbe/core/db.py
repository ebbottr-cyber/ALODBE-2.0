"""SQLite (WAL) access layer.

* One database file owned by ALODBE 2.0 (default ``var/alodbe.db``). Legacy databases
  from older systems are never opened, migrated or deleted.
* Short-lived connections per unit of work (safe across threads, low memory).
* Versioned, forward-only schema migrations.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

MIGRATIONS: list[tuple[int, str]] = [
    (
        1,
        """
        CREATE TABLE settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE risk_limits (
            market_id TEXT PRIMARY KEY,
            payload TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE paper_accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            market_id TEXT NOT NULL,
            currency TEXT NOT NULL,
            initial_cash TEXT NOT NULL,
            cash TEXT NOT NULL,
            fee_bps TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE paper_orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_id INTEGER NOT NULL REFERENCES paper_accounts(id),
            market_id TEXT NOT NULL,
            symbol TEXT NOT NULL,
            side TEXT NOT NULL CHECK (side IN ('buy','sell')),
            order_type TEXT NOT NULL,
            quantity TEXT NOT NULL,
            status TEXT NOT NULL,
            reject_reason TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_paper_orders_account ON paper_orders(account_id);

        CREATE TABLE paper_fills (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL REFERENCES paper_orders(id),
            account_id INTEGER NOT NULL REFERENCES paper_accounts(id),
            symbol TEXT NOT NULL,
            side TEXT NOT NULL,
            quantity TEXT NOT NULL,
            price TEXT NOT NULL,
            fee TEXT NOT NULL,
            realized_pnl TEXT NOT NULL,
            price_source TEXT NOT NULL,
            filled_at TEXT NOT NULL
        );
        CREATE INDEX idx_paper_fills_account ON paper_fills(account_id, filled_at);

        CREATE TABLE paper_positions (
            account_id INTEGER NOT NULL REFERENCES paper_accounts(id),
            symbol TEXT NOT NULL,
            quantity TEXT NOT NULL,
            avg_price TEXT NOT NULL,
            last_price TEXT NOT NULL,
            realized_pnl TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (account_id, symbol)
        );

        CREATE TABLE ai_models (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            integration TEXT NOT NULL,
            market_id TEXT,
            version INTEGER NOT NULL,
            status TEXT NOT NULL,
            params TEXT NOT NULL,
            metrics TEXT,
            artifact_path TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (name, version)
        );

        CREATE TABLE ai_training_jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            model_id INTEGER NOT NULL REFERENCES ai_models(id),
            status TEXT NOT NULL,
            dataset TEXT NOT NULL,
            error TEXT,
            metrics TEXT,
            created_at TEXT NOT NULL,
            started_at TEXT,
            finished_at TEXT
        );
        """,
    ),
    (
        2,
        """
        CREATE TABLE equity_history_series (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            market_id TEXT NOT NULL CHECK (market_id IN ('bist','nasdaq','nyse','xetra')),
            instrument_id TEXT NOT NULL,
            timeframe TEXT NOT NULL,
            source_id TEXT NOT NULL,
            permission_ref TEXT NOT NULL,
            price_basis TEXT NOT NULL CHECK (price_basis IN ('raw','adjusted')),
            UNIQUE (market_id, instrument_id, timeframe)
        );

        CREATE TABLE equity_history_bars (
            series_id INTEGER NOT NULL REFERENCES equity_history_series(id),
            opened_utc TEXT NOT NULL,
            open TEXT NOT NULL,
            high TEXT NOT NULL,
            low TEXT NOT NULL,
            close TEXT NOT NULL,
            volume TEXT NOT NULL,
            source_sha256 TEXT NOT NULL,
            ingested_utc TEXT NOT NULL,
            PRIMARY KEY (series_id, opened_utc)
        );
        """,
    ),
    (
        3,
        """
        CREATE TABLE bealod_shadow_samples (
            mint TEXT NOT NULL,
            pair_address TEXT NOT NULL,
            quote_mint TEXT NOT NULL,
            retrieved_utc TEXT NOT NULL,
            price_usd TEXT NOT NULL,
            liquidity_usd TEXT,
            PRIMARY KEY (mint, pair_address, quote_mint, retrieved_utc)
        );

        CREATE TABLE bealod_shadow_attempts (
            mint TEXT PRIMARY KEY,
            attempted_utc TEXT NOT NULL,
            status TEXT NOT NULL
        );
        """,
    ),
    (
        4,
        """
        CREATE TABLE bealod_paper_intents (
            account_id INTEGER NOT NULL REFERENCES paper_accounts(id),
            intent_key TEXT NOT NULL,
            order_id INTEGER NOT NULL UNIQUE REFERENCES paper_orders(id),
            mint TEXT NOT NULL,
            pair_address TEXT NOT NULL,
            quote_mint TEXT NOT NULL,
            source_id TEXT NOT NULL,
            quote_ref TEXT NOT NULL,
            quote_observed_utc TEXT NOT NULL,
            signal_utc TEXT,
            raw_price_usd TEXT NOT NULL,
            reason TEXT NOT NULL,
            PRIMARY KEY (account_id, intent_key),
            UNIQUE (account_id, source_id, quote_ref)
        );
        """,
    ),
    (
        5,
        """
        CREATE TABLE ai_research_artifacts (
            job_id INTEGER PRIMARY KEY REFERENCES ai_training_jobs(id),
            model_id INTEGER NOT NULL REFERENCES ai_models(id),
            format TEXT NOT NULL,
            payload TEXT NOT NULL,
            sha256 TEXT NOT NULL,
            byte_count INTEGER NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_ai_artifacts_model ON ai_research_artifacts(model_id);
        """,
    ),
    (
        6,
        """
        ALTER TABLE paper_positions ADD COLUMN marked_at TEXT;
        ALTER TABLE paper_positions ADD COLUMN mark_source TEXT;
        ALTER TABLE paper_accounts ADD COLUMN peak_equity TEXT;
        CREATE TABLE paper_daily_equity (
            account_id INTEGER NOT NULL REFERENCES paper_accounts(id),
            local_date TEXT NOT NULL,
            start_equity TEXT NOT NULL,
            recorded_at TEXT NOT NULL,
            PRIMARY KEY (account_id, local_date)
        )
        """,
    ),
    (
        7,
        """
        CREATE TABLE ai_model_promotions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            market_id TEXT NOT NULL,
            model_id INTEGER NOT NULL REFERENCES ai_models(id),
            job_id INTEGER NOT NULL REFERENCES ai_training_jobs(id),
            gate TEXT NOT NULL,
            operator_note TEXT NOT NULL,
            action TEXT NOT NULL CHECK (action IN ('promote','rollback_restore')),
            promoted_at TEXT NOT NULL,
            retired_at TEXT,
            retired_reason TEXT CHECK (retired_reason IN ('superseded','rolled_back'))
        );
        CREATE UNIQUE INDEX idx_one_champion_per_market
            ON ai_model_promotions(market_id) WHERE retired_at IS NULL
        """,
    ),
    (
        8,
        """
        ALTER TABLE paper_daily_equity ADD COLUMN basis TEXT;
        CREATE TABLE paper_equity_marks (
            account_id INTEGER NOT NULL REFERENCES paper_accounts(id),
            recorded_at TEXT NOT NULL,
            equity TEXT NOT NULL,
            open_positions INTEGER NOT NULL,
            oldest_mark_at TEXT,
            source TEXT NOT NULL,
            PRIMARY KEY (account_id, recorded_at)
        );
        ALTER TABLE paper_orders ADD COLUMN client_key TEXT;
        CREATE UNIQUE INDEX idx_paper_orders_client_key
            ON paper_orders(account_id, client_key) WHERE client_key IS NOT NULL;
        CREATE TABLE paper_funding (
            account_id INTEGER NOT NULL REFERENCES paper_accounts(id),
            symbol TEXT NOT NULL,
            funding_time TEXT NOT NULL,
            rate TEXT NOT NULL,
            mark_price TEXT NOT NULL,
            quantity TEXT NOT NULL,
            amount TEXT NOT NULL,
            source_id TEXT NOT NULL,
            applied_at TEXT NOT NULL,
            PRIMARY KEY (account_id, symbol, funding_time)
        );
        CREATE TABLE auto_paper_workers (
            market_id TEXT PRIMARY KEY,
            account_id INTEGER REFERENCES paper_accounts(id),
            enabled INTEGER NOT NULL DEFAULT 0,
            approved_note TEXT,
            approved_at TEXT,
            state TEXT NOT NULL,
            reason TEXT,
            heartbeat_at TEXT,
            last_cycle_at TEXT,
            last_price_at TEXT,
            last_signal TEXT,
            last_signal_at TEXT,
            owner_instance TEXT,
            cycles INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE auto_paper_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            market_id TEXT NOT NULL,
            account_id INTEGER,
            at TEXT NOT NULL,
            kind TEXT NOT NULL,
            symbol TEXT,
            detail TEXT NOT NULL
        );
        CREATE INDEX idx_auto_paper_events_market ON auto_paper_events(market_id, id);
        CREATE TABLE auto_paper_trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            market_id TEXT NOT NULL,
            account_id INTEGER NOT NULL REFERENCES paper_accounts(id),
            symbol TEXT NOT NULL,
            direction TEXT NOT NULL CHECK (direction IN ('long','short')),
            strategy_id TEXT NOT NULL,
            model_id INTEGER,
            regime TEXT,
            entry_order_id INTEGER NOT NULL UNIQUE REFERENCES paper_orders(id),
            entry_price TEXT NOT NULL,
            quantity TEXT NOT NULL,
            entry_fee TEXT NOT NULL,
            stop_price TEXT NOT NULL,
            take_price TEXT NOT NULL,
            entry_reason TEXT NOT NULL,
            opened_at TEXT NOT NULL,
            exit_order_id INTEGER UNIQUE REFERENCES paper_orders(id),
            exit_price TEXT,
            exit_fee TEXT,
            exit_reason TEXT,
            closed_at TEXT,
            gross_pnl TEXT,
            funding TEXT,
            net_pnl TEXT,
            status TEXT NOT NULL CHECK (status IN ('open','closed'))
        );
        CREATE UNIQUE INDEX idx_one_open_auto_trade
            ON auto_paper_trades(account_id, symbol) WHERE status='open';
        CREATE TABLE academy_feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trade_id INTEGER NOT NULL UNIQUE REFERENCES auto_paper_trades(id),
            market_id TEXT NOT NULL,
            account_id INTEGER NOT NULL,
            strategy_id TEXT NOT NULL,
            model_id INTEGER,
            symbol TEXT NOT NULL,
            direction TEXT NOT NULL,
            gross_pnl TEXT NOT NULL,
            fees TEXT NOT NULL,
            funding TEXT NOT NULL,
            net_pnl TEXT NOT NULL,
            return_pct TEXT NOT NULL,
            holding_seconds INTEGER NOT NULL,
            exit_reason TEXT NOT NULL,
            regime TEXT,
            signal_correct INTEGER NOT NULL,
            fixture INTEGER NOT NULL DEFAULT 0,
            recorded_at TEXT NOT NULL
        );
        ALTER TABLE ai_training_jobs ADD COLUMN owner_instance TEXT;
        ALTER TABLE ai_training_jobs ADD COLUMN owner_pid INTEGER;
        ALTER TABLE ai_training_jobs ADD COLUMN owner_started TEXT;
        ALTER TABLE ai_training_jobs ADD COLUMN worker_pid INTEGER;
        ALTER TABLE ai_training_jobs ADD COLUMN worker_started TEXT;
        ALTER TABLE ai_training_jobs ADD COLUMN heartbeat_at TEXT;
        ALTER TABLE ai_model_promotions ADD COLUMN previous_promotion_id INTEGER
            REFERENCES ai_model_promotions(id);
        ALTER TABLE ai_model_promotions ADD COLUMN artifact_sha256 TEXT;
        UPDATE ai_model_promotions SET previous_promotion_id = (
            SELECT MAX(p.id) FROM ai_model_promotions p
            WHERE p.market_id = ai_model_promotions.market_id
              AND p.id < ai_model_promotions.id AND p.retired_reason = 'superseded'
        ) WHERE action = 'promote'
        """,
    ),
    (
        9,
        """
        CREATE TABLE market_candles (
            source_id TEXT NOT NULL,
            market_id TEXT NOT NULL,
            symbol TEXT NOT NULL,
            timeframe TEXT NOT NULL,
            open_time INTEGER NOT NULL,
            open TEXT NOT NULL,
            high TEXT NOT NULL,
            low TEXT NOT NULL,
            close TEXT NOT NULL,
            volume TEXT NOT NULL,
            close_time INTEGER NOT NULL,
            received_at TEXT NOT NULL,
            PRIMARY KEY (source_id, market_id, symbol, timeframe, open_time)
        ) WITHOUT ROWID;
        CREATE TABLE data_sync_state (
            source_id TEXT NOT NULL,
            market_id TEXT NOT NULL,
            symbol TEXT NOT NULL,
            timeframe TEXT NOT NULL,
            last_open_time INTEGER,
            last_success_at TEXT,
            last_attempt_at TEXT,
            last_error TEXT,
            consecutive_errors INTEGER NOT NULL DEFAULT 0,
            next_attempt_at TEXT,
            bars_stored INTEGER NOT NULL DEFAULT 0,
            conflicts INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (source_id, market_id, symbol, timeframe)
        );
        CREATE TABLE bealod_candidates (
            mint TEXT PRIMARY KEY,
            pair_address TEXT NOT NULL,
            quote_mint TEXT NOT NULL,
            dex_id TEXT,
            symbol TEXT,
            price_usd TEXT,
            liquidity_usd TEXT,
            volume_h24_usd TEXT,
            txns_h24 INTEGER,
            pair_created_at TEXT,
            mint_authority TEXT,
            freeze_authority TEXT,
            token_program TEXT,
            risky_extensions TEXT,
            round_trip_loss TEXT,
            status TEXT NOT NULL CHECK (status IN ('eligible','rejected','unverified')),
            reasons TEXT NOT NULL,
            unverified TEXT NOT NULL,
            observed_at TEXT NOT NULL,
            checked_at TEXT
        );
        CREATE INDEX bealod_candidates_status ON bealod_candidates(status, liquidity_usd)
        """,
    ),
    (
        10,
        # V2.0.021/022: trailing stop, price excursion (MFE/MAE), signal score, model
        # version and risk per trade; the same facts in the Academy feedback row.
        """
        ALTER TABLE auto_paper_trades ADD COLUMN trail_pct TEXT;
        ALTER TABLE auto_paper_trades ADD COLUMN initial_stop_price TEXT;
        ALTER TABLE auto_paper_trades ADD COLUMN best_price TEXT;
        ALTER TABLE auto_paper_trades ADD COLUMN worst_price TEXT;
        ALTER TABLE auto_paper_trades ADD COLUMN signal_score TEXT;
        ALTER TABLE auto_paper_trades ADD COLUMN model_version TEXT;
        ALTER TABLE auto_paper_trades ADD COLUMN risk_pct TEXT;
        ALTER TABLE academy_feedback ADD COLUMN entry_reason TEXT;
        ALTER TABLE academy_feedback ADD COLUMN signal_score TEXT;
        ALTER TABLE academy_feedback ADD COLUMN model_version TEXT;
        ALTER TABLE academy_feedback ADD COLUMN risk_pct TEXT;
        ALTER TABLE academy_feedback ADD COLUMN mfe_pct TEXT;
        ALTER TABLE academy_feedback ADD COLUMN mae_pct TEXT
        """,
    ),
    (
        11,
        # V2.0.022: operator-visible learning requests (retrain / quarantine), advice only.
        # One open request per subject and action; resolving it never changes a model.
        """
        CREATE TABLE academy_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            market_id TEXT NOT NULL,
            subject_kind TEXT NOT NULL CHECK (subject_kind IN ('strategy','model')),
            subject TEXT NOT NULL,
            action TEXT NOT NULL CHECK (action IN ('retrain','quarantine')),
            evidence TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('open','acknowledged','dismissed')),
            note TEXT,
            created_at TEXT NOT NULL,
            resolved_at TEXT
        );
        CREATE UNIQUE INDEX academy_requests_open
            ON academy_requests(market_id, subject_kind, subject, action) WHERE status='open'
        """,
    ),
    (
        12,
        # V2.0.023: strategy optimization runs (walk-forward reports, advice only).
        """
        CREATE TABLE strategy_optimizations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            market_id TEXT NOT NULL,
            symbol TEXT NOT NULL,
            adapter_id TEXT NOT NULL,
            timeframe TEXT NOT NULL,
            families TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('running','completed','failed')),
            progress TEXT NOT NULL,
            decision TEXT,
            report TEXT,
            error TEXT,
            created_at TEXT NOT NULL,
            finished_at TEXT
        );
        CREATE INDEX strategy_optimizations_market ON strategy_optimizations(market_id, id)
        """,
    ),
    (
        13,
        # V2.0.025: equity REPLAY research runs, stored apart from the live paper ledger
        # (no paper_accounts / paper_orders reference). Academy V2 marks every live row
        # with its execution mode and price sources; legacy rows stay NULL (= live paper).
        """
        CREATE TABLE replay_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            market_id TEXT NOT NULL CHECK (market_id IN ('bist','nasdaq','nyse','xetra')),
            symbol TEXT NOT NULL,
            adapter_id TEXT NOT NULL,
            timeframe TEXT NOT NULL,
            strategy_id TEXT NOT NULL,
            strategy_version TEXT NOT NULL,
            mode TEXT NOT NULL CHECK (mode = 'REPLAY'),
            currency TEXT NOT NULL,
            config TEXT NOT NULL,
            input_sha256 TEXT,
            status TEXT NOT NULL CHECK (status IN ('completed','failed')),
            report TEXT,
            error TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX replay_runs_market ON replay_runs(market_id, id);
        CREATE TABLE replay_trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER NOT NULL REFERENCES replay_runs(id),
            seq INTEGER NOT NULL,
            market_id TEXT NOT NULL,
            symbol TEXT NOT NULL,
            direction TEXT NOT NULL,
            entry_at TEXT NOT NULL,
            entry_price TEXT NOT NULL,
            exit_at TEXT,
            exit_price TEXT,
            quantity TEXT NOT NULL,
            commission TEXT NOT NULL,
            slippage TEXT NOT NULL,
            net_pnl TEXT,
            entry_reason TEXT NOT NULL,
            exit_reason TEXT,
            status TEXT NOT NULL CHECK (status IN ('open','closed')),
            UNIQUE(run_id, seq)
        );
        ALTER TABLE academy_feedback ADD COLUMN execution_mode TEXT;
        ALTER TABLE academy_feedback ADD COLUMN entry_source TEXT;
        ALTER TABLE academy_feedback ADD COLUMN exit_source TEXT
        """,
    ),
    (
        14,
        """
        CREATE TABLE equity_sync_state (
            market_id TEXT NOT NULL,
            instrument_id TEXT NOT NULL,
            timeframe TEXT NOT NULL,
            job_sha256 TEXT NOT NULL,
            next_session TEXT NOT NULL,
            last_attempt_utc TEXT NOT NULL,
            next_attempt_utc TEXT,
            consecutive_errors INTEGER NOT NULL DEFAULT 0,
            last_error TEXT,
            quality_json TEXT,
            PRIMARY KEY (market_id, instrument_id, timeframe)
        );
        CREATE TABLE equity_sync_source_pause (
            host TEXT PRIMARY KEY,
            next_attempt_utc TEXT NOT NULL
        )
        """,
    ),
    (
        15,
        """
        ALTER TABLE auto_paper_workers ADD COLUMN execution_mode TEXT;
        CREATE TABLE delayed_equity_intents (
            account_id INTEGER NOT NULL REFERENCES paper_accounts(id),
            symbol TEXT NOT NULL,
            client_key TEXT NOT NULL,
            generated_at TEXT NOT NULL,
            target_open_at TEXT NOT NULL,
            side TEXT NOT NULL CHECK (side IN ('buy','sell')),
            reason TEXT NOT NULL,
            trade_id INTEGER REFERENCES auto_paper_trades(id),
            signal_context TEXT NOT NULL,
            PRIMARY KEY (account_id, symbol)
        );
        CREATE TABLE delayed_equity_executions (
            order_id INTEGER PRIMARY KEY REFERENCES paper_orders(id),
            price_type TEXT NOT NULL CHECK (price_type='OBSERVED_BAR_CLOSE'),
            source_id TEXT NOT NULL,
            permission_ref TEXT NOT NULL,
            signal_at TEXT NOT NULL,
            opened_at TEXT NOT NULL,
            closed_at TEXT NOT NULL,
            observed_at TEXT NOT NULL,
            available_at TEXT NOT NULL,
            received_at TEXT NOT NULL,
            simulated_at TEXT NOT NULL,
            observed_price TEXT NOT NULL,
            slippage_bps TEXT NOT NULL
        )
        """,
    ),
    (
        16,
        """
        ALTER TABLE bealod_candidates ADD COLUMN risk_attempted_at TEXT
        """,
    ),
]
#: Highest schema this code knows. A newer database is refused, never downgraded.
SCHEMA_VERSION = MIGRATIONS[-1][0]


class Database:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA synchronous = NORMAL")
        return conn

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = self._connect()
        try:
            mode = conn.execute("PRAGMA journal_mode = WAL").fetchone()[0]
            if str(mode).lower() != "wal":
                raise RuntimeError(f"SQLite WAL mode could not be enabled (got {mode!r})")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                "version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL DEFAULT "
                "(strftime('%Y-%m-%dT%H:%M:%fZ','now')))"
            )
            applied = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
            if applied and max(applied) > SCHEMA_VERSION:
                raise RuntimeError(
                    f"database schema {max(applied)} is newer than this release "
                    f"({SCHEMA_VERSION}); restore the matching backup instead"
                )
            for version, sql in MIGRATIONS:
                if version in applied:
                    continue
                conn.execute("BEGIN IMMEDIATE")
                try:
                    for statement in filter(None, (s.strip() for s in sql.split(";"))):
                        conn.execute(statement)
                    conn.execute("INSERT INTO schema_migrations(version) VALUES (?)", (version,))
                    conn.execute("COMMIT")
                except Exception:
                    conn.execute("ROLLBACK")
                    raise
        finally:
            conn.close()

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Serialized write transaction (BEGIN IMMEDIATE)."""
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            else:
                conn.execute("COMMIT")
        finally:
            conn.close()

    def health(self) -> dict[str, object]:
        try:
            with self.connection() as conn:
                mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
                version = conn.execute(
                    "SELECT COALESCE(MAX(version), 0) FROM schema_migrations"
                ).fetchone()[0]
                integrity = conn.execute("PRAGMA quick_check").fetchone()[0]
            ok = str(mode).lower() == "wal" and integrity == "ok"
            return {
                "ok": ok,
                "journal_mode": mode,
                "schema_version": version,
                "integrity": integrity,
                "path": str(self.path),
            }
        except sqlite3.Error as exc:
            return {"ok": False, "error": str(exc), "path": str(self.path)}
