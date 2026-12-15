from datetime import UTC, datetime
from decimal import Decimal

import pytest

from alodbe.data.base import AdapterState, Candle, DataSourceError, Timeframe
from alodbe.data.csv_adapter import CsvFileAdapter

HEADER = "open_time,open,high,low,close,volume\n"


def test_missing_directory_is_not_configured(tmp_path):
    a = CsvFileAdapter(tmp_path / "none", markets=("bist",))
    assert a.health().state is AdapterState.NOT_CONFIGURED
    assert a.list_symbols() == []


def test_empty_directory_is_not_configured(tmp_path):
    assert CsvFileAdapter(tmp_path, ("bist",)).health().state is AdapterState.NOT_CONFIGURED


def test_reads_sorted_and_filters(tmp_path):
    (tmp_path / "THYAO_1d.csv").write_text(
        HEADER
        + "2026-01-02T00:00:00Z,11,12,10,11.5,100\n"
        + "1767225600,10,11,9,10.5,50\n"  # 2026-01-01 epoch seconds
        + "1767398400000,12,13,11,12.5,70\n"  # 2026-01-03 epoch ms
    )
    a = CsvFileAdapter(tmp_path, markets=("bist",))
    assert a.health().state is AdapterState.READY
    assert a.list_symbols() == ["THYAO"]
    candles = a.fetch_candles("THYAO", Timeframe.D1)
    assert [c.close for c in candles] == [Decimal("10.5"), Decimal("11.5"), Decimal("12.5")]
    later = a.fetch_candles("THYAO", Timeframe.D1, start=datetime(2026, 1, 2, tzinfo=UTC))
    assert len(later) == 2
    assert len(a.fetch_candles("THYAO", Timeframe.D1, limit=1)) == 1


def test_bad_rows_raise(tmp_path):
    (tmp_path / "X_1h.csv").write_text(HEADER + "2026-01-01T00:00:00Z,10,9,8,10,1\n")
    with pytest.raises(DataSourceError, match="X_1h.csv:2"):
        CsvFileAdapter(tmp_path, ("nyse",)).fetch_candles("X", Timeframe.H1)
    with pytest.raises(DataSourceError):
        CsvFileAdapter(tmp_path, ("nyse",)).fetch_candles("NOPE", Timeframe.H1)


def test_candle_requires_tz():
    with pytest.raises(ValueError):
        Candle("X", Timeframe.D1, datetime(2026, 1, 1), *(Decimal(1),) * 5)


@pytest.mark.parametrize("symbol", ["../escape", "A/B", "A\\B", "C:escape", ".."])
def test_csv_symbol_cannot_escape_root(tmp_path, symbol):
    adapter = CsvFileAdapter(tmp_path, ("nyse",))
    with pytest.raises(DataSourceError, match="invalid_csv_symbol"):
        adapter.fetch_candles(symbol, Timeframe.D1)


@pytest.mark.parametrize("price", ["0", "-1", "NaN", "Infinity"])
def test_candle_rejects_invalid_prices(price):
    with pytest.raises(ValueError):
        Candle("X", Timeframe.D1, datetime(2026, 1, 1, tzinfo=UTC), *(Decimal(price),) * 5)
