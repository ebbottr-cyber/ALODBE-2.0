"""V131 catalog: same answers as the direct scan, without scanning the snapshot."""

import sqlite3
import threading
import time
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from alodbe.data.base import AdapterState, Timeframe
from alodbe.data.history_catalog import V131Catalog
from alodbe.data.v131_archive import V131ArchiveAdapter

DAY = 86400
BASE = 1_700_006_400


def _archive(path, fragmented=True):
    """Fixture archive: series inserted one after another, then appended daily updates."""
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE bars (market TEXT, venue TEXT, instrument_id TEXT, interval TEXT, "
            "opened_utc INTEGER, open TEXT, high TEXT, low TEXT, close TEXT, volume TEXT, "
            "source TEXT, fetched_utc INTEGER)"
        )
        series = [("XETRA", "XETR", f"XETR:S{i}") for i in range(30)]
        series += [("BIST", "XBIST", f"XBIST:S{i}") for i in range(10)]
        series += [("SOLANA_DEXTERM_PRO", "SOLANA", "MINT1")]

        def row(m, v, s, day):
            price = str(Decimal(10) + Decimal(day % 7))
            return (m, v, s, "1d", BASE + day * DAY, price, price, price, price, "100", "fx", 0)

        for m, v, s in series:
            conn.executemany(
                "INSERT INTO bars VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                [row(m, v, s, d) for d in range(300)],
            )
        if fragmented:
            for d in range(300, 310):  # updates interleave all series
                conn.executemany(
                    "INSERT INTO bars VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    [row(m, v, s, d) for m, v, s in series],
                )
    return path


@pytest.fixture
def archive(tmp_path):
    return _archive(tmp_path / "v131.sqlite3")


def _catalog(archive, tmp_path):
    catalog = V131Catalog(archive, tmp_path / "cache" / "v131.catalog.sqlite3")
    catalog.ensure(background=False)
    assert catalog.ready()
    return catalog


def test_catalog_reads_match_direct_scan(archive, tmp_path):
    catalog = _catalog(archive, tmp_path)
    direct = V131ArchiveAdapter(archive, "xetra")
    indexed = V131ArchiveAdapter(archive, "xetra", catalog)
    assert indexed.health().state is AdapterState.READY
    assert indexed.list_symbols() == direct.list_symbols()
    start = datetime.fromtimestamp(BASE + 250 * DAY, UTC)
    end = datetime.fromtimestamp(BASE + 305 * DAY, UTC)
    for kwargs in (
        {"limit": 60},
        {"limit": 5},
        {},
        {"start": start, "end": end},
        {"end": end, "limit": 9},
    ):
        assert indexed.fetch_candles("XETR:S7", Timeframe.D1, **kwargs) == direct.fetch_candles(
            "XETR:S7", Timeframe.D1, **kwargs
        ), kwargs
    status = catalog.status()
    assert status["series"] == 41 and status["bars"] == 41 * 310
    # 41 initial runs plus one run per series per interleaved update day.
    assert status["runs"] == 41 + 41 * 10


def test_catalog_lookup_uses_indexes_not_scans(archive, tmp_path):
    catalog = _catalog(archive, tmp_path)
    with sqlite3.connect(catalog.path) as conn:
        plans = [
            " ".join(r[3] for r in conn.execute("EXPLAIN QUERY PLAN " + q, p))
            for q, p in (
                (
                    "SELECT 1 FROM series WHERE market=? AND venue=? AND bars>0 LIMIT 1",
                    ("BIST", "XBIST"),
                ),
                (
                    "SELECT r.start_rowid FROM runs r JOIN series s ON s.id=r.series_id "
                    "WHERE s.market=? AND s.venue=? AND s.instrument_id=? AND s.interval=?",
                    ("BIST", "XBIST", "XBIST:S1", "1d"),
                ),
            )
        ]
    assert all("SCAN" not in plan.replace("SCAN CONSTANT", "") for plan in plans), plans
    with sqlite3.connect(archive) as conn:
        plan = " ".join(
            r[3]
            for r in conn.execute(
                "EXPLAIN QUERY PLAN SELECT opened_utc FROM bars WHERE rowid BETWEEN ? AND ? "
                "AND market=?",
                (1, 10, "BIST"),
            )
        )
    assert "SEARCH bars USING INTEGER PRIMARY KEY" in plan


def test_catalog_never_writes_the_snapshot_and_rebuilds_when_it_changes(archive, tmp_path):
    before = archive.read_bytes()
    catalog = _catalog(archive, tmp_path)
    assert archive.read_bytes() == before
    assert not (archive.parent / "v131.sqlite3-wal").exists()
    with sqlite3.connect(archive) as conn:  # a different snapshot replaces the old one
        conn.execute("DELETE FROM bars WHERE market='SOLANA_DEXTERM_PRO'")
    catalog._last_check = 0
    assert not catalog.ready()
    adapter = V131ArchiveAdapter(archive, "bealod_solana", catalog)
    # Stale catalog: falls back to the direct query, never to a wrong answer.
    assert adapter.health().state is AdapterState.NOT_CONFIGURED
    catalog.ensure(background=False)
    assert catalog.ready() and catalog.has_rows("SOLANA_DEXTERM_PRO", "SOLANA") is False


def test_catalog_survives_restart_without_rebuilding(archive, tmp_path):
    _catalog(archive, tmp_path)
    reopened = V131Catalog(archive, tmp_path / "cache" / "v131.catalog.sqlite3")
    assert reopened.ready()


def test_build_removes_temp_files_left_by_a_stopped_process(archive, tmp_path):
    cache = tmp_path / "cache"
    cache.mkdir()
    stale = cache / "v131.catalog.sqlite3.building-99999"
    stale.write_bytes(b"partial")
    other = cache / "unrelated.sqlite3"
    other.write_bytes(b"keep")
    _catalog(archive, tmp_path)
    assert not stale.exists() and other.read_bytes() == b"keep"
    assert sorted(p.name for p in cache.iterdir()) == ["unrelated.sqlite3", "v131.catalog.sqlite3"]


def test_missing_archive_builds_nothing(tmp_path):
    catalog = V131Catalog(tmp_path / "absent.sqlite3", tmp_path / "cache" / "c.sqlite3")
    catalog.ensure(background=False)
    assert not catalog.ready() and not (tmp_path / "cache" / "c.sqlite3").exists()


def test_dashboard_does_not_wait_for_a_slow_office_probe(settings, clock):
    from alodbe.office.bridge import LocalOfficeHealthBridge

    release = threading.Event()

    def slow_fetch(port, ca):
        release.wait(5)
        return {"ok": True, "version": "1", "db": "wal", "llm": "AI_CONNECTED"}

    bridge = LocalOfficeHealthBridge(8443, settings.data_dir / "ca.pem", clock, fetch=slow_fetch)
    started = time.monotonic()
    report = bridge.status(refresh=True, wait=False)
    assert time.monotonic() - started < 0.5
    assert report["reason"] == "NOT_PROBED"
    release.set()
    deadline = time.monotonic() + 5
    while bridge.status()["reason"] == "NOT_PROBED" and time.monotonic() < deadline:
        time.sleep(0.01)
    assert bridge.status()["state"] == "health_reachable"


def test_terminal_uses_catalog_pages_and_preserves_snapshot(archive, tmp_path, services, client):
    from alodbe.data.registry import DataSourceRegistry

    before = archive.read_bytes()
    catalog = _catalog(archive, tmp_path)
    registry = DataSourceRegistry()
    for market_id in ("bist", "xetra"):
        registry.register(V131ArchiveAdapter(archive, market_id, catalog))
    services.data_sources = registry
    services.history_catalog = catalog
    query = {"market_id": "bist", "q": "xbist:s", "limit": 2}
    first = client.get("/api/data/instruments", params=query).json()
    assert first["currency"] == "TRY"
    assert first["status"] == "HISTORICAL"
    assert first["items"] == [
        {"symbol": "XBIST:S0", "timeframes": ["1d"]},
        {"symbol": "XBIST:S1", "timeframes": ["1d"]},
    ]
    second = client.get(
        "/api/data/instruments", params={**query, "after": first["next_cursor"]}
    ).json()
    assert second["items"][0]["symbol"] == "XBIST:S2"
    assert client.get("/api/data/instruments", params={**query, "q": "%"}).json()["items"] == []
    chart_query = {
        "market_id": "bist",
        "adapter_id": "v131_bist",
        "symbol": "XBIST:S0",
        "limit": 10,
    }
    chart = client.get("/api/data/chart", params=chart_query).json()
    assert len(chart["bars"]) == 10
    assert chart["currency"] == "TRY" and chart["data_status"] == "HISTORICAL"
    assert chart["bar_age_seconds"] > 0 and chart["execution_price_source"] is False
    mismatch = client.get("/api/data/chart", params={**chart_query, "market_id": "xetra"})
    assert mismatch.status_code == 422
    radar = client.get(
        "/api/research/technical-scan", params={"market_id": "bist", "q": "xbist:s0"}
    ).json()
    assert len(radar["items"]) == 1 and radar["items"][0]["sample_rows"] == 65
    assert radar["items"][0]["metrics"]["relative_volume20"] == "1"
    cross_params = {
        "market_id": "bist",
        "adapter_id": "v131_bist",
        "symbol": "XBIST:S0",
        "other_market_id": "xetra",
        "other_adapter_id": "v131_xetra",
        "other_symbol": "XETR:S0",
    }
    same_returns = client.get("/api/research/cross-asset", params=cross_params)
    assert same_returns.status_code == 200
    assert same_returns.json()["correlation"] == 1
    assert Decimal(same_returns.json()["beta_a_vs_b"]) == 1
    lagged = client.get("/api/research/cross-asset", params={**cross_params, "lag": 1}).json()
    assert lagged["observations"] == same_returns.json()["observations"] - 1
    assert lagged["lag_observations"] == 1
    assert archive.read_bytes() == before
