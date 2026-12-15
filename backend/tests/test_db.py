from alodbe.core.db import MIGRATIONS, Database


def test_initialize_enables_wal_and_is_idempotent(tmp_path):
    db = Database(tmp_path / "x" / "t.db")
    db.initialize()
    db.initialize()  # second run must not re-apply migrations
    health = db.health()
    assert health["ok"] is True
    assert health["journal_mode"] == "wal"
    assert health["schema_version"] == MIGRATIONS[-1][0]
    with db.connection() as conn:
        count = conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0]
    assert count == len(MIGRATIONS)


def test_transaction_rolls_back_on_error(tmp_path):
    db = Database(tmp_path / "t.db")
    db.initialize()
    try:
        with db.transaction() as conn:
            conn.execute("INSERT INTO settings(key,value,updated_at) VALUES('a','1','now')")
            raise RuntimeError("boom")
    except RuntimeError:
        pass
    with db.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM settings").fetchone()[0] == 0


def test_health_reports_failure_for_unreadable_db(tmp_path):
    db = Database(tmp_path / "missing-dir" / "never.db")
    health = db.health()
    assert health["ok"] is False
