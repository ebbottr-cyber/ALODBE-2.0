"""In-place update: backup, code swap, migration, preservation checks and rollback.

The Windows-only steps (DPAPI, port probe, pip, the smoke server) are replaced by
fixtures here; the Windows CI job runs the real update on an installed package.
"""

import hashlib
import importlib.util
import json
import sqlite3
from argparse import Namespace
from pathlib import Path

import pytest

from alodbe.config import REPO_ROOT
from alodbe.core.db import MIGRATIONS, Database

SCRIPT = REPO_ROOT / "scripts" / "windows_deploy.py"
OLD = "a" * 64
NEW = "b" * 64
TOKEN = "t" * 48


@pytest.fixture
def deploy():
    spec = importlib.util.spec_from_file_location("windows_update_under_test", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _release(deploy, root: Path, commit: str, files: dict[str, str]) -> None:
    digests = {}
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        digests[name] = hashlib.sha256(text.encode()).hexdigest()
    manifest = {
        "schema": deploy.SCHEMA,
        "commit": commit,
        "real_orders_allowed": False,
        "files": digests,
    }
    (root / "release-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def _files(deploy, marker: str, extra: dict[str, str]) -> dict[str, str]:
    base = {
        "backend/pyproject.toml": f"version {marker}",
        "frontend/dist/index.html": f"<title>ALODBE {marker}</title>",
        "scripts/windows_deploy.py": f"# {marker}",
        deploy.FULL_LOCK: "locked",
        deploy.BUILD_LOCK: "locked-build",
    }
    return {**base, **extra}


def _v8_database(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT "
        "NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')))"
    )
    for version, sql in MIGRATIONS:
        if version > 8:
            break
        for statement in filter(None, (s.strip() for s in sql.split(";"))):
            conn.execute(statement)
        conn.execute("INSERT INTO schema_migrations(version) VALUES (?)", (version,))
    conn.execute(
        "INSERT INTO paper_accounts(name, market_id, currency, initial_cash, cash, fee_bps,"
        " created_at) VALUES ('BEALOD', 'bealod_solana', 'USD', '1000', '987.5', '10',"
        " '2026-12-01T00:00:00Z')"
    )
    conn.close()


def _history(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE bars (instrument_id TEXT, open_time INTEGER, close TEXT)")
    conn.executemany("INSERT INTO bars VALUES ('BIST:THYAO', ?, '1')", [(i,) for i in range(50)])
    conn.commit()
    conn.close()


@pytest.fixture
def installed(deploy, tmp_path, monkeypatch):
    root = tmp_path / "ALODBE-2.0"
    _release(deploy, root, OLD, _files(deploy, "old", {"backend/alodbe/gone.py": "old"}))
    (root / deploy.RUNTIME).write_text(
        json.dumps(
            {
                "schema": "alodbe.windows_install.v1",
                "commit": OLD,
                "profile": "full",
                "port": 8710,
                "etre_status_file": None,
                "real_orders_allowed": False,
                "auto_start": False,
                "state": "READY",
            }
        ),
        encoding="utf-8",
    )
    legacy_operator = {
        "schema": "alodbe.operator_config.v2",
        **deploy.V2_DEFAULTS,
        "binance_observations_approved": True,
        "solana_observations_approved": False,
        "bealod_auto_scan": False,
        "bealod_watchlist": [],
        "office_health_port": None,
        "office_ca_file": None,
        "office_read_token_configured": False,
        "real_orders_allowed": False,
    }
    (root / deploy.OPERATOR_FILE).write_text(json.dumps(legacy_operator), encoding="utf-8")
    _v8_database(root / "var" / "alodbe.db")
    (root / "var" / "history").mkdir()
    _history(root / "var" / "history" / "v131.sqlite3")
    (root / "secrets").mkdir()
    (root / "secrets" / "operator.dpapi").write_bytes(TOKEN.encode())
    package = tmp_path / "package"
    _release(deploy, package, NEW, _files(deploy, "new", {"backend/alodbe/added.py": "new"}))

    monkeypatch.setattr(deploy, "SOURCE", package)
    monkeypatch.setattr(deploy, "require_windows", lambda: None)
    monkeypatch.setattr(deploy, "require_update_memory", lambda: None)
    monkeypatch.setattr(deploy, "check_port", lambda port: None)
    monkeypatch.setattr(deploy, "dpapi", lambda data, protect: data)
    calls = []
    monkeypatch.setattr(deploy, "reinstall_project", lambda r, p: calls.append(("pip", p)))

    def migrate(r):
        Database(r / "var" / "alodbe.db").initialize()
        return MIGRATIONS[-1][0]

    monkeypatch.setattr(deploy, "migrate", migrate)
    return root, package, calls


def _args(**kw):
    return Namespace(**{"root": "", "commit": NEW, "installed_commit": OLD, **kw})


def test_update_backs_up_migrates_and_preserves_ledger_and_history(deploy, installed, capsys):
    root, _, calls = installed
    history = root / "var" / "history" / "v131.sqlite3"
    history_before = history.read_bytes()
    smoked = []
    deploy.smoke = lambda r, receipt, token, log: smoked.append((receipt["commit"], token))

    deploy.update(_args(root=str(root)))

    out = capsys.readouterr().out
    assert "UPDATE_PASS" in out
    assert smoked == [(NEW, TOKEN)]
    assert calls == [("pip", "full")]
    receipt = json.loads((root / deploy.RUNTIME).read_text())
    assert receipt["commit"] == NEW and receipt["updated_from"] == OLD
    assert receipt["real_orders_allowed"] is False
    assert (root / "backend/alodbe/added.py").is_file()
    assert not (root / "backend/alodbe/gone.py").exists()
    assert json.loads((root / "release-manifest.json").read_text())["commit"] == NEW
    operator = json.loads((root / deploy.OPERATOR_FILE).read_text())
    assert operator["schema"] == "alodbe.operator_config.v5"
    assert operator["binance_observations_approved"] is True  # kept
    assert operator["binance_signal_source"] == "etre_file"  # new choice off
    db = deploy.database_fingerprint(root / "var" / "alodbe.db")
    assert db["schema_version"] == MIGRATIONS[-1][0]
    assert db["tables"]["paper_accounts"]["rows"] == 1
    assert history.read_bytes() == history_before
    assert (root / "secrets" / "operator.dpapi").read_bytes() == TOKEN.encode()
    backups = list((root / "backups").iterdir())
    assert len(backups) == 1
    manifest = deploy.verify_backup(backups[0])
    assert "alodbe.db" in manifest["files"]
    assert "code/backend/alodbe/gone.py" in manifest["files"]
    assert not any("secrets" in n or "history" in n for n in manifest["files"])
    saved = deploy.database_fingerprint(backups[0] / "alodbe.db")
    assert saved["schema_version"] == 8


def test_failed_update_rolls_back_code_config_and_database(deploy, installed, capsys):
    root, _, _ = installed
    before = deploy.database_fingerprint(root / "var" / "alodbe.db")
    operator_before = (root / deploy.OPERATOR_FILE).read_text()

    def broken_smoke(*_):
        raise RuntimeError("SMOKE_BACKEND_NOT_READY")

    deploy.smoke = broken_smoke
    with pytest.raises(RuntimeError, match="SMOKE_BACKEND_NOT_READY"):
        deploy.update(_args(root=str(root)))

    assert "ROLLBACK_COMPLETE" in capsys.readouterr().err
    after = deploy.database_fingerprint(root / "var" / "alodbe.db")
    assert after == before and after["schema_version"] == 8
    assert json.loads((root / deploy.RUNTIME).read_text())["commit"] == OLD
    assert (root / deploy.OPERATOR_FILE).read_text() == operator_before
    assert (root / "backend/alodbe/gone.py").is_file()
    assert not (root / "backend/alodbe/added.py").exists()
    deploy.verified_manifest(root, OLD)  # installed hashes match the old release again


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"installed_commit": "c" * 64}, "INSTALLED_COMMIT_MISMATCH"),
        ({"commit": "c" * 64}, "RELEASE_MANIFEST_MISMATCH"),
    ],
)
def test_update_refuses_wrong_identity_before_touching_anything(deploy, installed, change, error):
    root, _, calls = installed
    with pytest.raises(ValueError, match=error):
        deploy.update(_args(root=str(root), **change))
    assert not (root / "backups").exists() and calls == []


def test_update_refuses_tampered_install_and_changed_dependency_lock(deploy, installed):
    root, package, calls = installed
    (root / "backend/pyproject.toml").write_text("edited on the server", encoding="utf-8")
    with pytest.raises(ValueError, match="PACKAGE_FILE_HASH_MISMATCH"):
        deploy.update(_args(root=str(root)))
    (root / "backend/pyproject.toml").write_text("version old", encoding="utf-8")
    _release(
        deploy,
        package,
        NEW,
        _files(deploy, "new", {deploy.FULL_LOCK: "different", "backend/alodbe/added.py": "new"}),
    )
    with pytest.raises(ValueError, match="UPDATE_DEPENDENCY_LOCK_CHANGED"):
        deploy.update(_args(root=str(root)))
    assert not (root / "backups").exists() and calls == []


def test_ledger_change_is_detected(deploy, installed):
    root, _, _ = installed
    database = root / "var" / "alodbe.db"
    before = deploy.database_fingerprint(database)
    conn = sqlite3.connect(database)
    conn.execute("UPDATE paper_accounts SET cash = '1'")
    conn.commit()
    conn.close()
    with pytest.raises(RuntimeError, match="UPDATE_CHANGED_EXISTING_TABLE: paper_accounts"):
        deploy.check_preserved(before, deploy.database_fingerprint(database), migrated=True)


def test_manual_backup_and_rollback_keep_data_and_need_explicit_db_restore(
    deploy, installed, capsys
):
    """V2.0.025: operator rollback to the release saved by an update; nothing is deleted."""
    root, _, calls = installed
    deploy.smoke = lambda *a: None
    deploy.update(_args(root=str(root)))
    update_backup = json.loads((root / deploy.RUNTIME).read_text())["update_backup"]
    name = Path(update_backup).name
    history = (root / "var" / "history" / "v131.sqlite3").read_bytes()

    manual = deploy.manual_backup(Namespace(root=str(root)))
    assert "BACKUP_PASS" in capsys.readouterr().out
    deploy.verify_backup(manual)

    args = Namespace(root=str(root), backup=name, restore_database=False)
    with pytest.raises(ValueError, match="ROLLBACK_REQUIRES_DATABASE_RESTORE_FLAG"):
        deploy.rollback(args)  # migrated database is newer than the old release
    for bad in ("../x", "nope", "20261216T000000Z-../../x"):
        with pytest.raises(ValueError, match="ROLLBACK_BACKUP_NAME_INVALID"):
            deploy.rollback(Namespace(root=str(root), backup=bad, restore_database=True))

    deploy.rollback(Namespace(root=str(root), backup=name, restore_database=True))
    out = capsys.readouterr().out
    assert "ROLLBACK_PASS" in out and "ROLLBACK_TO: " + OLD in out
    assert json.loads((root / deploy.RUNTIME).read_text())["commit"] == OLD
    deploy.verified_manifest(root, OLD)
    assert deploy.database_fingerprint(root / "var" / "alodbe.db")["schema_version"] == 8
    assert (root / "var" / "history" / "v131.sqlite3").read_bytes() == history
    # every earlier state is still on disk: update backup, manual backup, safety backup
    names = sorted(p.name for p in (root / "backups").iterdir())
    assert len(names) == 3 and any("-pre-rollback-" in n for n in names)
    safety = next(p for p in (root / "backups").iterdir() if "-pre-rollback-" in p.name)
    saved = deploy.database_fingerprint(safety / "alodbe.db")
    assert saved["schema_version"] == MIGRATIONS[-1][0]  # migrated DB kept, not deleted
    assert calls[-1] == ("pip", "full")


def test_release_manifest_accepts_packaged_handoff(deploy, tmp_path):
    files = _files(deploy, "candidate", {"FINAL_PROGRESS.md": "Deployment checkpoint"})
    root = tmp_path / "candidate"
    _release(deploy, root, NEW, files)
    manifest = deploy.verified_manifest(root, NEW)
    assert manifest["files"]["FINAL_PROGRESS.md"] == deploy.sha256(root / "FINAL_PROGRESS.md")
