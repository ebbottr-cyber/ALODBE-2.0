import json
from datetime import timedelta
from decimal import Decimal

from fastapi.testclient import TestClient

from alodbe.data.news_snapshot import read_news
from alodbe.main import create_app


def test_dashboard_empty_state_is_not_invented(client):
    result = client.get("/api/dashboard")
    assert result.status_code == 200
    body = result.json()
    assert len(body["markets"]) == 6
    assert body["portfolio"]["totals_by_currency"] == []
    assert body["portfolio"]["positions"] == []
    assert body["portfolio"]["daily_equity_change"] is None
    assert body["etre"]["summary"] is None
    assert body["bealod"]["max_open_positions"] == 5
    assert body["news"]["status"] == "not_configured"
    assert body["academy"]["model_execution_authorized"] is False
    assert body["real_orders_allowed"] is False


def test_dashboard_separates_currencies_and_last_fill_marks(client, services):
    for market, amount in (("bist", "10000"), ("nasdaq", "2000"), ("nyse", "3000")):
        services.ledger.create_account(
            services.markets.get(market), market, Decimal(amount), Decimal("10")
        )
    account = services.ledger.list_accounts()[1]
    with services.db.transaction() as conn:
        conn.execute("UPDATE paper_accounts SET cash='1799' WHERE id=?", (account["id"],))
        # Explicit accounting fixture, not a market observation or an executed order.
        conn.execute(
            "INSERT INTO paper_positions(account_id,symbol,quantity,avg_price,last_price,"
            "realized_pnl,updated_at) VALUES(?,?,?,?,?,?,?)",
            (account["id"], "ABC", "2", "100", "110", "0", services.clock.now().isoformat()),
        )
    before = services.ledger.list_accounts()
    report = client.get("/api/dashboard").json()
    portfolio = report["portfolio"]
    totals = {row["currency"]: row for row in portfolio["totals_by_currency"]}
    assert set(totals) == {"TRY", "USD"}
    assert Decimal(totals["TRY"]["equity"]) == Decimal("10000")
    assert Decimal(totals["USD"]["equity"]) == Decimal("5019")
    assert Decimal(totals["USD"]["net_pnl_last_fill"]) == Decimal("19")
    assert portfolio["position_count"] == 1
    assert portfolio["marking"] == "last_fill_or_server_quote_mark_not_streaming"
    assert portfolio["positions"][0]["unrealized_pnl_last_fill"] == "20"
    assert report["etre"]["summary"] is None
    assert services.ledger.list_accounts() == before


def test_news_is_explicitly_local_and_stale_or_invalid_records_not_displayed(tmp_path, clock):
    path = tmp_path / "news-snapshot.json"
    now = clock.now()
    data = {
        "schema": "alodbe.news_snapshot.v1",
        "source": "fixture",
        "permission_ref": "fixture-only",
        "updated_at": now.isoformat(),
        "items": [
            {
                "title": "Fixture headline",
                "url": "https://example.invalid/news",
                "publisher": "Fixture publisher",
                "published_at": (now - timedelta(minutes=10)).isoformat(),
            }
        ],
    }
    path.write_text(json.dumps(data), encoding="utf-8")
    report = read_news(path, now)
    assert report["status"] == "local_snapshot"
    assert report["items"][0]["title"] == "Fixture headline"
    assert report["publisher_verified"] is False
    assert report["network_used"] is False
    stale = read_news(path, now + timedelta(minutes=31))
    assert stale["status"] == "stale" and not stale["items"]
    data["items"][0]["url"] = "javascript:alert(1)"
    path.write_text(json.dumps(data), encoding="utf-8")
    invalid = read_news(path, now)
    assert invalid["status"] == "invalid" and not invalid["items"]


def test_dashboard_not_available_to_office_reader(settings):
    from dataclasses import replace

    token = "a" * 40
    with TestClient(create_app(settings=replace(settings, office_read_token=token))) as client:
        assert client.get("/api/dashboard").status_code == 401
        response = client.get("/api/dashboard", headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 401


def test_every_market_reports_honest_auto_paper_status(client):
    markets = {m["id"]: m for m in client.get("/api/dashboard").json()["markets"]}
    assert len(markets) == 6
    for market in markets.values():
        # Without approved sources nothing can run; each market names what is missing.
        assert market["auto_paper"] == "BLOCKED"
        assert market["ai_model"]["status"] == "MODEL_NOT_CONNECTED"
        assert market["worker"]["enabled"] is False
        assert market["academy_feedback_count"] == 0
        assert market["history"] == {"closed_trades": 0, "last_closed_at": None, "open_trades": 0}
        assert market["blockers"]
        assert market["promoted_ai_model"] is None
        assert market["model_promotion_requires_operator"] is True
        assert market["paper_accounts"] == 0 and market["last_paper_fill_at"] is None
        assert market["risk"]["kill_switch_active"] is False
    assert "etre_signal_contract_not_published" in markets["binance_futures"]["blockers"]
    assert "bealod_size_quote_provider_not_configured" in markets["bealod_solana"]["blockers"]
    assert "execution_quote_source_not_configured" in markets["nasdaq"]["blockers"]
    assert markets["bealod_solana"]["risk"]["max_open_positions"] == 5
