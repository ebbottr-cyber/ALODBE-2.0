from datetime import UTC, datetime
from decimal import Decimal

import pytest

from alodbe.markets.base import EngineState, OrderRequest, OrderValidationError
from alodbe.markets.registry import MARKET_IDS, MarketRegistry

MINT = "So11111111111111111111111111111111111111112"


def test_six_independent_engines():
    reg = MarketRegistry()
    assert set(MARKET_IDS) == {
        "binance_futures",
        "bealod_solana",
        "bist",
        "nasdaq",
        "nyse",
        "xetra",
    }
    engines = reg.all()
    assert len({id(e) for e in engines}) == 6
    assert len({type(e) for e in engines}) == 6
    reg.get("bist").enabled = False
    assert reg.get("bist").state() is EngineState.DISABLED
    assert reg.get("xetra").state() is EngineState.NO_DATA_SOURCE


@pytest.mark.parametrize(
    ("market", "at", "expected"),
    [
        ("bist", datetime(2026, 12, 15, 7, 0, tzinfo=UTC), True),  # 10:00 Istanbul
        ("bist", datetime(2026, 12, 15, 6, 59, tzinfo=UTC), False),
        ("bist", datetime(2026, 12, 13, 10, 0, tzinfo=UTC), False),  # Sunday
        ("nasdaq", datetime(2026, 12, 15, 14, 30, tzinfo=UTC), True),  # 9:30 EST
        ("nasdaq", datetime(2026, 7, 15, 13, 30, tzinfo=UTC), True),  # 9:30 EDT
        ("nyse", datetime(2026, 12, 15, 21, 0, tzinfo=UTC), False),  # 16:00 close
        ("xetra", datetime(2026, 12, 15, 16, 29, tzinfo=UTC), True),  # 17:29 Berlin
        ("xetra", datetime(2026, 12, 15, 16, 30, tzinfo=UTC), False),
        ("binance_futures", datetime(2026, 12, 13, 3, 0, tzinfo=UTC), True),
        ("bealod_solana", datetime(2026, 12, 13, 3, 0, tzinfo=UTC), True),
    ],
)
def test_sessions(market, at, expected):
    assert MarketRegistry().get(market).is_session_open(at) is expected


def _order(**kw):
    base = dict(
        symbol="AAPL", side="buy", quantity=Decimal("1"), price=Decimal("10"), price_source="test"
    )
    base.update(kw)
    return OrderRequest(**base)


def test_equity_requires_whole_shares():
    with pytest.raises(OrderValidationError):
        MarketRegistry().get("nyse").validate_order(_order(quantity=Decimal("1.5")))


def test_symbol_normalization():
    reg = MarketRegistry()
    assert reg.get("bist").validate_order(_order(symbol="thyao.is")).symbol == "THYAO"
    assert reg.get("xetra").validate_order(_order(symbol="sap.de")).symbol == "SAP"
    o = _order(symbol="btc/usdt", quantity=Decimal("0.001"))
    assert reg.get("binance_futures").validate_order(o).symbol == "BTCUSDT"


def test_bealod_requires_mint_address_and_keeps_case():
    eng = MarketRegistry().get("bealod_solana")
    assert eng.validate_order(_order(symbol=MINT)).symbol == MINT
    with pytest.raises(OrderValidationError):
        eng.validate_order(_order(symbol="BONK"))


def test_rejects_non_market_orders_and_missing_price_source():
    eng = MarketRegistry().get("nasdaq")
    with pytest.raises(OrderValidationError):
        eng.validate_order(_order(order_type="limit"))
    with pytest.raises(OrderValidationError):
        eng.validate_order(_order(price_source="  "))


def test_engine_ready_only_with_healthy_adapter(tmp_path):
    from alodbe.data.csv_adapter import CsvFileAdapter
    from alodbe.data.registry import DataSourceRegistry

    ds = DataSourceRegistry()
    ds.register(CsvFileAdapter(tmp_path / "csv", markets=("bist",)))
    reg = MarketRegistry(ds)
    assert reg.get("bist").state() is EngineState.NO_DATA_SOURCE
    (tmp_path / "csv").mkdir()
    assert reg.get("bist").state() is EngineState.NO_DATA_SOURCE  # empty directory
    (tmp_path / "csv" / "THYAO_1d.csv").write_text("open_time,open,high,low,close,volume\n")
    assert reg.get("bist").state() is EngineState.READY
    assert reg.get("nyse").state() is EngineState.NO_DATA_SOURCE
