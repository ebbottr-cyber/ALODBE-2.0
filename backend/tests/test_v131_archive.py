import hashlib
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
