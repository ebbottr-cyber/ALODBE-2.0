from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from alodbe.data.base import AdapterState, Candle, DataSourceError, Timeframe
from alodbe.data.equity_updates import EquitySeries, import_update
from alodbe.data.quality import assess_candles

HEADER = "open_time,open,high,low,close,volume\n"
D = Decimal


def row(day, price="10"):
    return f"2026-01-{day:02d}T00:00:00+00:00,{price},{price},{price},{price},100\n"


@pytest.fixture
def series():
    return EquitySeries("nasdaq", "XNAS:ABC", Timeframe.D1, "fixture", "test-only", "raw")


def test_dry_run_idempotent_incremental_import(services, series, tmp_path):
    path = tmp_path / "update.csv"
    path.write_text(HEADER + row(1) + row(2), encoding="utf-8")
    adapter = services.data_sources.get("updates_nasdaq")
    dry = import_update(services.db, services.clock, path, series)
    assert not dry.applied and dry.new_rows == 2
    assert adapter.health().state is AdapterState.NOT_CONFIGURED
    result = import_update(services.db, services.clock, path, series, apply=True)
    assert result.applied and result.new_rows == 2 and result.unchanged_rows == 0
    assert result.input_sha256 == dry.input_sha256
    path.write_text(HEADER + row(2) + row(3), encoding="utf-8")
    update = import_update(services.db, services.clock, path, series, apply=True)
    assert update.new_rows == 1 and update.unchanged_rows == 1
    repeat = import_update(services.db, services.clock, path, series, apply=True)
    assert repeat.new_rows == 0 and repeat.unchanged_rows == 2
    assert adapter.list_symbols() == ["XNAS:ABC"]
    bars = adapter.fetch_candles("XNAS:ABC", Timeframe.D1)
    assert len(bars) == 3 and bars[-1].close == D("10")
    assert adapter.fetch_candles("XNAS:ABC", Timeframe.D1, limit=1) == bars[-1:]
    assert services.data_sources.get("updates_nyse").list_symbols() == []
    assert not services.quotes.is_configured("nasdaq")


def test_conflict_rolls_back_whole_batch(services, series, tmp_path):
    path = tmp_path / "update.csv"
    path.write_text(HEADER + row(2), encoding="utf-8")
    import_update(services.db, services.clock, path, series, apply=True)
    path.write_text(HEADER + row(1) + row(2, "11"), encoding="utf-8")
    with pytest.raises(DataSourceError, match="equity_history_conflict_no_overwrite"):
        import_update(services.db, services.clock, path, series, apply=True)
    bars = services.data_sources.get("updates_nasdaq").fetch_candles("XNAS:ABC", Timeframe.D1)
    assert len(bars) == 1 and bars[0].close == D("10")
    path.write_text(HEADER + row(3), encoding="utf-8")
    with pytest.raises(DataSourceError, match="equity_series_provenance_conflict"):
        import_update(
            services.db, services.clock, path, replace(series, price_basis="adjusted"), apply=True
        )


@pytest.mark.parametrize("lines", [row(1) + row(1), row(2) + row(1), row(1, "NaN"), row(1, "0")])
def test_invalid_input_never_creates_series(services, series, tmp_path, lines):
    path = tmp_path / "update.csv"
    path.write_text(HEADER + lines, encoding="utf-8")
    with pytest.raises(DataSourceError):
        import_update(services.db, services.clock, path, series, apply=True)
    assert services.data_sources.get("updates_nasdaq").list_symbols() == []


def test_gap_candidates_exclude_overnight_and_daily(services):
    engine = services.markets.get("nasdaq")
    start = datetime(2026, 1, 5, 15, tzinfo=UTC)
    times = [start, start + timedelta(minutes=10), start + timedelta(days=1)]
    bars = [Candle("ABC", Timeframe.M5, stamp, D(1), D(1), D(1), D(1), D(1)) for stamp in times]
    report = assess_candles(bars, "ABC", Timeframe.M5, services.clock.now(), engine)
    assert report.structurally_valid
    assert report.candidate_missing_bars == 1
    assert report.gap_scope == "same_regular_session"
    daily = [replace(bar, timeframe=Timeframe.D1) for bar in bars]
    daily_report = assess_candles(daily, "ABC", Timeframe.D1, services.clock.now(), engine)
    assert daily_report.candidate_missing_bars == 0


def test_unclosed_and_duplicate_bars_are_rejected(services):
    now = services.clock.now()
    bar = Candle("ABC", Timeframe.M5, now, D(1), D(1), D(1), D(1), D(1))
    report = assess_candles([bar, bar], "ABC", Timeframe.M5, now)
    assert report.unclosed_rows == 2
    assert report.duplicate_rows == 1
    assert not report.structurally_valid


def test_quality_api_scopes_adapter_and_reports_observed_rows(client, services, series, tmp_path):
    path = tmp_path / "update.csv"
    path.write_text(HEADER + row(1) + row(2), encoding="utf-8")
    import_update(services.db, services.clock, path, series, apply=True)
    params = {
        "market_id": "nasdaq",
        "adapter_id": "updates_nasdaq",
        "symbol": series.instrument_id,
        "timeframe": "1d",
        "limit": 1,
    }
    response = client.get("/api/data/quality", params=params)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "structural_checks_passed"
    assert body["quality"]["rows"] == 1
    assert body["sample_only"] and not body["execution_allowed"]
    mismatch = client.get("/api/data/quality", params={**params, "market_id": "nyse"})
    assert mismatch.status_code == 422
    empty = client.get("/api/data/quality", params={**params, "symbol": "MISSING"}).json()
    assert empty["status"] == "rejected" and empty["quality"]["rows"] == 0
    # A running research workload holds the shared lease: the scan waits its turn (409).
    with services.research_gate.reserve("training"):
        busy = client.get("/api/data/quality", params=params)
    assert busy.status_code == 409 and busy.json()["detail"] == "RESEARCH_WORKER_BUSY"
    assert services.research_gate.status()["active_workload"] is None
    assert client.get("/api/data/quality", params=params).status_code == 200
