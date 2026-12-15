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
]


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
