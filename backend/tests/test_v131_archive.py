import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from alodbe.data.base import AdapterState, DataSourceError, Timeframe
from alodbe.data.v131_archive import V131ArchiveAdapter, create_snapshot, open_read_only


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "legacy.sqlite3"
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute(
            "CREATE TABLE bars (market TEXT, venue TEXT, instrument_id TEXT, interval TEXT, "
            "opened_utc INTEGER, open TEXT, high TEXT, low TEXT, close TEXT, volume TEXT, "
            "source TEXT, fetched_utc INTEGER)"
        )
        rows = [
            ("BIST", "XBIST", "XBIST:ABC", "1d", 1767225600),
            ("BIST", "XBIST", "XBIST:ABC", "1d", 1767312000),
            ("US_EQUITIES", "NASDAQ", "ABC", "1d", 1767225600),
            ("US_EQUITIES", "NYSE", "ABC", "1d", 1767225600),
            ("BINANCE_FUTURES", "COINM", "COINM:BTCUSD_PERP", "1d", 1767225600),
            ("BINANCE_FUTURES", "USDM", "USDM:BTCUSDT", "1d", 1767225600),
        ]
        conn.executemany(
            "INSERT INTO bars VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            [(*row, "10", "12", "9", "11", "100", "fixture", row[4] + 86400) for row in rows],
        )
    return path


def test_snapshot_is_read_only_and_cannot_overwrite(source, tmp_path):
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    target = create_snapshot(source, tmp_path / "new")
    assert target.is_file() and target != source
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before
    with pytest.raises(DataSourceError), open_read_only(target) as conn:
        conn.execute("DELETE FROM bars")
    with pytest.raises(FileExistsError):
        create_snapshot(source, tmp_path / "new")


def test_market_identity_and_time_filter(source, tmp_path):
    target = create_snapshot(source, tmp_path / "new")
    bist = V131ArchiveAdapter(target, "bist")
    assert bist.health().state is AdapterState.READY
    assert bist.list_symbols() == ["XBIST:ABC"]
    candles = bist.fetch_candles("XBIST:ABC", Timeframe.D1)
    assert len(candles) == 2 and candles[0].close == Decimal("11")
    assert candles[0].open_time == datetime(2026, 1, 1, tzinfo=UTC)
    assert bist.fetch_candles("XBIST:ABC", Timeframe.D1, limit=1) == candles[-1:]
    assert (
        bist.fetch_candles("XBIST:ABC", Timeframe.D1, start=datetime(2026, 1, 2, tzinfo=UTC))
        == candles[-1:]
    )
    assert bist.fetch_candles("ABC", Timeframe.D1) == []
    for market in ("nasdaq", "nyse"):
        adapter = V131ArchiveAdapter(target, market)
        assert len(adapter.fetch_candles("ABC", Timeframe.D1)) == 1
    futures = V131ArchiveAdapter(target, "binance_futures")
    assert futures.list_symbols() == ["USDM:BTCUSDT"]
    assert V131ArchiveAdapter(target, "xetra").health().state is AdapterState.NOT_CONFIGURED


def test_bad_schema_does_not_publish_snapshot(tmp_path):
    source = tmp_path / "bad.sqlite3"
    with closing(sqlite3.connect(source)) as conn, conn:
        conn.execute("CREATE TABLE bars (x INTEGER)")
    data_dir = tmp_path / "new"
    with pytest.raises(DataSourceError, match="v131_bars_schema_mismatch"):
        create_snapshot(source, data_dir)
    assert not (data_dir / "history" / "v131.sqlite3").exists()


def test_runtime_registers_archive_without_enabling_quotes(source, services):
    from alodbe.services import build_services

    create_snapshot(source, services.settings.data_dir)
    svc = build_services(services.settings, clock=services.clock)
    try:
        adapter = svc.data_sources.get("v131_bist")
        assert adapter.health().state is AdapterState.READY
        with pytest.raises(DataSourceError, match="execution_quote_source_not_configured"):
            svc.quotes.resolve("bist", "ABC", "buy", Decimal("1"))
    finally:
        svc.close()


def test_csv_data_is_not_shared_across_markets(services):
    root = services.settings.data_dir / "csv" / "nasdaq"
    root.mkdir(parents=True)
    (root / "ABC_1d.csv").write_text(
        "open_time,open,high,low,close,volume\n2026-01-01T00:00:00Z,1,1,1,1,1\n"
    )
    assert services.data_sources.get("csv_nasdaq").health().state is AdapterState.READY
    assert services.data_sources.get("csv_nyse").health().state is AdapterState.NOT_CONFIGURED
    assert services.markets.get("nasdaq").state().value == "ready"
    assert services.markets.get("nyse").state().value == "no_data_source"


def _wal_source(path):
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA wal_autocheckpoint=0")
    conn.execute(
        "CREATE TABLE bars (market TEXT, venue TEXT, instrument_id TEXT, interval TEXT, "
        "opened_utc INTEGER, open TEXT, high TEXT, low TEXT, close TEXT, volume TEXT, "
        "source TEXT, fetched_utc INTEGER)"
    )
    for i, day in enumerate((1767225600, 1767312000, 1767312000)):  # last row duplicates
        conn.execute(
            "INSERT INTO bars VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            ("BIST", "XBIST", "XBIST:ABC", "1d", day, "10", "12", "9", "11", "1", "f", day + i),
        )
    conn.commit()
    return conn


def test_wal_source_closed_gets_no_side_files_and_report_proves_it(tmp_path):
    legacy_dir = tmp_path / "legacy"
    legacy_dir.mkdir()
    source = legacy_dir / "v131.sqlite3"
    _wal_source(source).close()  # clean close checkpoints and removes -wal/-shm
    listing = sorted(p.name for p in legacy_dir.iterdir())
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    target = create_snapshot(source, tmp_path / "new")
    assert sorted(p.name for p in legacy_dir.iterdir()) == listing  # no -shm/-wal created
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before
    report = json.loads((target.parent / "v131.report.json").read_text("utf-8"))
    assert report["source_unchanged"] is True
    assert report["source_opened_by_sqlite"] is False
    assert report["source_before"] == report["source_after"]
    assert report["source_before"]["files"]["db"]["sha256"] == before
    assert report["duplicate_bar_rows"] == 1
    assert report["rows_by_market_venue"]["BIST/XBIST"]["rows"] == 3
    assert report["market_mapping"]["BIST/XBIST"] == "bist"
    assert report["integrity_quick_check"] == "ok"
    assert report["snapshot_sha256"] == hashlib.sha256(target.read_bytes()).hexdigest()
    assert sorted(p.name for p in target.parent.iterdir()) == ["v131.report.json", "v131.sqlite3"]


def test_wal_source_with_live_writer_is_copied_consistently_untouched(tmp_path):
    legacy_dir = tmp_path / "legacy"
    legacy_dir.mkdir()
    source = legacy_dir / "v131.sqlite3"
    writer = _wal_source(source)  # stays open: committed rows live only in the WAL
    try:
        wal = legacy_dir / "v131.sqlite3-wal"
        assert wal.stat().st_size > 0
        state = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in legacy_dir.iterdir()}
        target = create_snapshot(source, tmp_path / "new")
        after = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in legacy_dir.iterdir()}
        assert after == state
        with open_read_only(target) as conn:
            assert conn.execute("SELECT COUNT(*) FROM bars").fetchone()[0] == 3
    finally:
        writer.close()


def test_source_changing_during_copy_is_refused(tmp_path, monkeypatch):
    import alodbe.data.v131_archive as archive

    source = tmp_path / "legacy.sqlite3"
    _wal_source(source).close()
    states = iter(range(100))
    monkeypatch.setattr(archive, "_source_state", lambda _path: next(states))
    with pytest.raises(DataSourceError, match="v131_source_changing_during_copy"):
        create_snapshot(source, tmp_path / "new")
    assert not (tmp_path / "new" / "history" / "v131.sqlite3").exists()


def _crash_at(monkeypatch, nth_link):
    """Simulate a process crash at the n-th os.link of a publication."""
    import alodbe.data.v131_archive as archive

    real = archive.os.link
    calls = {"n": 0}

    def link(src, dst):
        calls["n"] += 1
        if calls["n"] == nth_link:
            raise KeyboardInterrupt("simulated crash")
        return real(src, dst)

    monkeypatch.setattr(archive.os, "link", link)


def test_crash_after_snapshot_link_is_recovered_without_overwrite(source, tmp_path, monkeypatch):
    from alodbe.data.v131_archive import recover_publication, verify_publication

    data = tmp_path / "new"
    # Links: 1 = pending report, 2 = snapshot, 3 = final report.
    _crash_at(monkeypatch, 3)
    with pytest.raises(KeyboardInterrupt):
        create_snapshot(source, data)
    monkeypatch.undo()
    history = data / "history"
    assert (history / "v131.sqlite3").exists() and not (history / "v131.report.json").exists()
    snapshot_hash = hashlib.sha256((history / "v131.sqlite3").read_bytes()).hexdigest()
    assert recover_publication(data) == "REPORT_RECOVERED"
    assert verify_publication(data) == "PUBLISHED_VERIFIED"
    assert hashlib.sha256((history / "v131.sqlite3").read_bytes()).hexdigest() == snapshot_hash
    with pytest.raises(FileExistsError):
        create_snapshot(source, data)


def test_crash_before_snapshot_link_allows_clean_retry(source, tmp_path, monkeypatch):
    data = tmp_path / "new"
    _crash_at(monkeypatch, 2)
    with pytest.raises(KeyboardInterrupt):
        create_snapshot(source, data)
    monkeypatch.undo()
    history = data / "history"
    assert not (history / "v131.sqlite3").exists()
    target = create_snapshot(source, data)  # stale pending set aside, not overwritten
    assert target.exists()
    assert any(p.name.startswith("v131.report.json.stale-") for p in history.iterdir())


def test_old_half_publish_orphan_report_is_quarantined_not_deleted(source, tmp_path):
    from alodbe.data.v131_archive import recover_publication

    history = tmp_path / "new" / "history"
    history.mkdir(parents=True)
    (history / "v131.report.json").write_text('{"legacy": true}')
    assert recover_publication(tmp_path / "new") == "ORPHAN_REPORT_QUARANTINED"
    kept = [p for p in history.iterdir() if p.name.startswith("v131.report.json.orphan-")]
    assert len(kept) == 1 and kept[0].read_text() == '{"legacy": true}'
    assert create_snapshot(source, tmp_path / "new").exists()


def test_report_hash_mismatch_is_detected(source, tmp_path):
    from alodbe.data.v131_archive import verify_publication

    target = create_snapshot(source, tmp_path / "new")
    report = target.parent / "v131.report.json"
    data = json.loads(report.read_text())
    data["snapshot_sha256"] = "0" * 64
    report.chmod(0o644)
    report.write_text(json.dumps(data))
    with pytest.raises(DataSourceError, match="v131_snapshot_report_hash_mismatch"):
        verify_publication(tmp_path / "new")
