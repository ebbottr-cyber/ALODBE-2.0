from datetime import timedelta
from decimal import Decimal

from alodbe.api.routes.research import aligned_returns
from alodbe.data.base import Candle, Timeframe


def test_cross_asset_pairs_only_identical_consecutive_intervals(clock):
    def bars(days):
        result = []
        for day in days:
            price = Decimal(100 + day)
            result.append(
                Candle(
                    "ABC",
                    Timeframe.D1,
                    clock.now() + timedelta(days=day),
                    price,
                    price,
                    price,
                    price,
                    Decimal(1),
                )
            )
        return result

    left, right = aligned_returns(bars([0, 1, 2, 3]), bars([0, 1, 3]))
    assert len(left) == len(right) == 1
    assert left == right == [Decimal("0.01")]


def test_dcf_and_reverse_dcf_are_scenarios_and_operator_protected(client):
    assumptions = {
        "currency": "USD",
        "base_free_cash_flow": "100",
        "annual_growth": "0",
        "discount_rate": "0.10",
        "terminal_growth": "0",
        "years": 5,
        "reference_enterprise_value": "1000",
    }
    path = "/api/research/valuation/dcf"
    assert client.post(path, json=assumptions, headers={"Authorization": ""}).status_code == 401
    res = client.post(path, json=assumptions)
    assert res.status_code == 200
    data = res.json()
    assert res.headers["cache-control"] == "no-store"
    assert data["enterprise_value"] == "1000.00"
    assert Decimal(data["implied_annual_growth"]) == 0
    assert data["currency"] == "USD" and data["execution_allowed"] is False
    assert len(data["sensitivity"]) == 9
    assert client.post(path, json={**assumptions, "terminal_growth": "0.1"}).status_code == 422


def test_paper_fill_history_is_empty_without_fills_and_is_scoped(client, services):
    row = services.ledger.create_account(
        services.markets.get("xetra"), "fixture", Decimal("1000"), Decimal(0)
    )
    path = f"/api/research/paper-fills/{row['id']}"
    res = client.get(path)
    assert res.status_code == 200
    assert res.json() == {
        "account_id": row["id"],
        "market_id": "xetra",
        "currency": "EUR",
        "mode": "PAPER_LEDGER",
        "items": [],
        "next_cursor": None,
    }
    assert client.get(path, params={"before_at": "2026-12-15T00:00:00Z"}).status_code == 422
    assert client.get("/api/research/paper-fills/12345").status_code == 404
