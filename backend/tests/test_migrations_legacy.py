"""Migrations 6, 7 and 8 on realistic old-schema databases (data kept, nothing lost)."""

from __future__ import annotations

import sqlite3
from contextlib import closing

import pytest

from alodbe.core.db import MIGRATIONS, Database
from alodbe.services import build_services


def _legacy_db(path, upto: int) -> None:
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT "
            "NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')))"
        )
        for version, sql in MIGRATIONS:
            if version > upto:
                break
            for statement in filter(None, (s.strip() for s in sql.split(";"))):
                conn.execute(statement)
            conn.execute("INSERT INTO schema_migrations(version) VALUES(?)", (version,))
        conn.execute(
            "INSERT INTO paper_accounts(name,market_id,currency,initial_cash,cash,fee_bps,"
            "created_at) VALUES('legacy','nasdaq','USD','10000','9000','0',"
            "'2026-01-02T00:00:00+00:00')"
        )
        conn.execute(
            "INSERT INTO paper_orders(account_id,market_id,symbol,side,order_type,quantity,"
            "status,created_at) VALUES(1,'nasdaq','AAPL','buy','market','10','filled',"
            "'2026-01-02T15:00:00+00:00')"
        )
        conn.execute(
            "INSERT INTO paper_positions(account_id,symbol,quantity,avg_price,last_price,"
            "realized_pnl,updated_at) VALUES(1,'AAPL','10','100','100','0',"
            "'2026-01-02T15:00:00+00:00')"
        )
        conn.execute(
            "INSERT INTO ai_models(name,integration,market_id,version,status,params,created_at,"
            "updated_at) VALUES('m','lightgbm','nasdaq',1,'training','{}','x','x')"
        )
        conn.execute(
            "INSERT INTO ai_training_jobs(model_id,status,dataset,created_at) "
            "VALUES(1,'running','{}','x')"
        )
        conn.commit()


def test_v5_database_upgrades_to_latest_and_keeps_data(tmp_path):
    path = tmp_path / "alodbe.db"
    _legacy_db(path, upto=5)
    db = Database(path)
    db.initialize()
    assert db.health()["schema_version"] == MIGRATIONS[-1][0] == 16
    with db.connection() as conn:
        assert conn.execute("SELECT cash FROM paper_accounts").fetchone()[0] == "9000"
        pos = conn.execute("SELECT * FROM paper_positions").fetchone()
        assert pos["quantity"] == "10" and pos["marked_at"] is None
        cols = {r[1] for r in conn.execute("PRAGMA table_info(ai_training_jobs)")}
        assert {"owner_instance", "owner_pid", "worker_pid", "heartbeat_at"} <= cols
        cols = {r[1] for r in conn.execute("PRAGMA table_info(paper_orders)")}
        assert "client_key" in cols
        for table in (
            "auto_paper_workers",
            "academy_feedback",
            "paper_equity_marks",
            "equity_sync_state",
            "equity_sync_source_pause",
            "delayed_equity_intents",
            "delayed_equity_executions",
        ):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    db.initialize()  # idempotent


def test_legacy_running_job_without_owner_is_recovered_on_start(tmp_path, settings, clock):
    settings.data_dir.mkdir(parents=True)
    _legacy_db(settings.db_path, upto=5)
    services = build_services(settings, clock=clock)
    try:
        job = services.training.get_job(1)
        assert job["status"] == "failed" and job["error"] == "interrupted_by_restart"
        # The legacy account still works with the new risk path.
        account = services.ledger.get_account(1)
        assert account["cash"] == "9000"
    finally:
        services.close()


def test_v7_promotion_chain_is_backfilled(tmp_path):
    path = tmp_path / "alodbe.db"
    _legacy_db(path, upto=7)
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("UPDATE ai_training_jobs SET status='succeeded'")
        rows = [
            (1, "promote", "2026-01-01", "2026-01-02", "superseded"),
            (1, "promote", "2026-01-02", "2026-01-03", "superseded"),
            (1, "promote", "2026-01-03", None, None),
        ]
        for model, action, at, retired, reason in rows:
            conn.execute(
                "INSERT INTO ai_model_promotions(market_id,model_id,job_id,gate,operator_note,"
                "action,promoted_at,retired_at,retired_reason) "
                "VALUES('nasdaq',?,1,'{}','n',?,?,?,?)",
                (model, action, at, retired, reason),
            )
        conn.commit()
    Database(path).initialize()
    with closing(sqlite3.connect(path)) as conn:
        chain = conn.execute(
            "SELECT id, previous_promotion_id FROM ai_model_promotions ORDER BY id"
        ).fetchall()
    assert chain == [(1, None), (2, 1), (3, 2)]


def test_second_instance_on_same_database_is_refused(settings, clock, tmp_path):
    """Single-instance lock (separate process): two backends must not share a DB."""
    import subprocess
    import sys

    services = build_services(settings, clock=clock)
    try:
        lock_path = str(settings.db_path) + ".lock"
        code = (
            "import sys; from alodbe.core.procident import InstanceLock, InstanceLockError\n"
            f"lock = InstanceLock(__import__('pathlib').Path({lock_path!r}))\n"
            "try:\n    lock.acquire()\nexcept InstanceLockError:\n    sys.exit(3)\n"
        )
        result = subprocess.run([sys.executable, "-c", code], timeout=60)
        assert result.returncode == 3
    finally:
        services.close()


def test_v8_database_upgrades_to_v9_and_newer_schema_is_refused(tmp_path):
    path = tmp_path / "alodbe.db"
    _legacy_db(path, upto=8)
    db = Database(path)
    db.initialize()
    with db.connection() as conn:
        assert conn.execute("SELECT cash FROM paper_accounts").fetchone()[0] == "9000"
        for table in ("market_candles", "data_sync_state", "bealod_candidates"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
        conn.execute("INSERT INTO schema_migrations(version) VALUES (99)")
    with pytest.raises(RuntimeError, match="newer than this release"):
        Database(path).initialize()
