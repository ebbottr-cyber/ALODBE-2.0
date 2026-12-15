import pytest

from alodbe.config import Settings
from alodbe.core.safety import (
    LIVE_TRADING_ENABLED,
    LiveTradingForbiddenError,
    TradingMode,
    assert_paper_mode,
)
from alodbe.main import create_app


def test_live_trading_constant_is_off():
    assert LIVE_TRADING_ENABLED is False


def test_assert_paper_mode():
    assert_paper_mode(TradingMode.PAPER)
    with pytest.raises(LiveTradingForbiddenError):
        assert_paper_mode("live")


def test_app_refuses_to_start_when_live_trading_requested(tmp_path):
    s = Settings(data_dir=tmp_path, live_trading_requested=True)
    with pytest.raises(LiveTradingForbiddenError):
        create_app(settings=s)


def test_live_order_via_api_is_forbidden(client):
    acc = client.post(
        "/api/paper/accounts",
        json={"name": "t", "market_id": "nasdaq", "initial_cash": "1000"},
    ).json()
    r = client.post(
        f"/api/paper/accounts/{acc['id']}/orders",
        json={
            "symbol": "AAPL",
            "side": "buy",
            "quantity": "1",
            "price": "100",
            "price_source": "test",
            "mode": "live",
        },
    )
    assert r.status_code == 403
    assert client.get(f"/api/paper/accounts/{acc['id']}/orders").json() == []
