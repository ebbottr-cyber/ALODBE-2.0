import hashlib
import json
import sqlite3
from contextlib import closing

from alodbe.markets.etre_audit import ACCOUNT, MARKET, audit_runtime
from alodbe.markets.etre_bridge import STRATEGY, UPSTREAM_COMMIT


def fixture_runtime(root, clock):
    stamp = clock.now().timestamp()
    db = root / "etre-paper.sqlite3"
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.executescript(
            """
            CREATE TABLE accounts (id TEXT, market TEXT, currency TEXT);
            CREATE TABLE balance_events (account_id TEXT, kind TEXT, delta REAL, created_at REAL);
            CREATE TABLE positions (account_id TEXT, status TEXT, margin REAL);
            CREATE TABLE equity_snapshots (account_id TEXT, equity REAL, created_at REAL);
            """
        )
        conn.execute("INSERT INTO accounts VALUES(?,?,?)", (ACCOUNT, MARKET, "USDT"))
        conn.executemany(
            "INSERT INTO balance_events VALUES(?,?,?,?)",
            [
                (ACCOUNT, "deposit", 10000, stamp - 86400),
                (ACCOUNT, "margin_lock", -100, stamp - 20),
                (ACCOUNT, "realized_pnl", 30, stamp - 10),
                (ACCOUNT, "fee", -2, stamp - 9),
                (ACCOUNT, "funding", -1, stamp - 8),
                ("other", "realized_pnl", 999, stamp - 1),
            ],
        )
        conn.execute("INSERT INTO positions VALUES(?,?,?)", (ACCOUNT, "OPEN", 100))
    payload = {
        "state": "RUNNING",
        "updated_at": stamp,
        "real_orders_allowed": False,
        "markets": [
            {
                "market": MARKET,
                "strategy": STRATEGY,
                "upstream_commit": UPSTREAM_COMMIT,
                "mode": "PAPER",
                "real_orders_allowed": False,
                "entry_enabled": True,
                "killed": False,
                "last_cycle": stamp,
                "blocks": [],
                "summary": {
                    "id": ACCOUNT,
                    "currency": "USDT",
                    "available": 9927,
                    "locked_margin": 100,
                    "open_positions": 1,
                    "realized_pnl": 30,
                    "fees_paid": 2,
                    "funding_pnl": -1,
                    "unrealized_pnl": 5,
                    "equity": 10032,
                },
            }
        ],
    }
    (root / "status.json").write_text(json.dumps(payload), encoding="utf-8")
    return db, payload


def test_audit_reconciles_cash_without_inventing_daily_equity(tmp_path, clock):
    db, _ = fixture_runtime(tmp_path, clock)
    digest = hashlib.sha256(db.read_bytes()).hexdigest()
    result = audit_runtime(tmp_path, clock.now())
    assert result["status"] == "ledger_balances_reconciled"
    assert result["today_realized_cash_flow"] == 27
    assert result["today_equity_change"] is None
    assert not result["mark_prices_independently_verified"]
    assert not result["execution_authorized"]
    assert hashlib.sha256(db.read_bytes()).hexdigest() == digest


def test_audit_rejects_report_mismatch(tmp_path, clock):
    _, payload = fixture_runtime(tmp_path, clock)
    payload["markets"][0]["summary"]["available"] += 600
    (tmp_path / "status.json").write_text(json.dumps(payload), encoding="utf-8")
    result = audit_runtime(tmp_path, clock.now())
    assert result["status"] == "unreconciled"
    assert result["reason"] == "ledger_report_mismatch"
    assert result["checks"]["available"] is False
    assert result["today_realized_cash_flow"] is None
