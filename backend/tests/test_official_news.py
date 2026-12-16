import json
import time
from datetime import timedelta
from email.utils import format_datetime
from urllib.error import URLError

from alodbe.data import official_news


def test_news_feed_keeps_source_times_and_research_metadata(client, services, clock, monkeypatch):
    now = clock.now()
    day = now.astimezone(official_news.ISTANBUL)
    link = f"/wps/wcm/connect/TR/TCMB+TR/Main+Menu/Duyurular/Basin/{day.year}/DUY{day.year}-1"
    source = f"https://www.tcmb.gov.tr{link}"
    calls = []

    def download(url):
        calls.append(url)
        return f'''<a href="{link}" title="Faiz Oranlarına İlişkin Basın Duyurusu"></a>
            <div class="collection-tag">{day:%d/%m/%Y}</div>'''.encode()

    monkeypatch.setattr(official_news, "download", download)
    snapshot = {
        "schema": "alodbe.news_snapshot.v1",
        "source": "Operator",
        "permission_ref": "fixture",
        "updated_at": now.isoformat(),
        "items": [
            {
                "title": "Operator annotation",
                "url": source,
                "publisher": "Operator",
                "published_at": (now - timedelta(minutes=1)).isoformat(),
                "strategy_impact": {
                    "strategy_id": "fixture-observer",
                    "market_id": "bist",
                    "summary": "Fixture assessment",
                    "evaluated_at": now.isoformat(),
                },
            }
        ],
    }
    (services.settings.data_dir / "news-snapshot.json").write_text(json.dumps(snapshot))
    path = "/api/research/news/feed?region=tr"
    assert client.get(path, headers={"Authorization": ""}).status_code == 401
    response = client.get(path)
    data = response.json()
    assert response.headers["Cache-Control"] == "no-store"
    assert len(data["items"]) == 1
    assert data["items"][0]["publisher"] == "TCMB"
    assert data["items"][0]["event_kind"] == "rates"
    assert data["items"][0]["published_at"] is None
    assert data["items"][0]["strategy_impact"]["market_id"] == "bist"
    assert data["execution_allowed"] is False
    assert client.get(path).status_code == 200
    assert len(calls) == 1
    assert client.get("/api/research/news").json()["status"] == "local_snapshot"


def test_official_news_marks_last_success_stale_after_upstream_failure(clock, monkeypatch):
    now = clock.now()
    source = official_news.SOURCES[1]
    stamp = format_datetime(now - timedelta(hours=1))
    rss = f"""<rss><channel>
       <item><title>Monetary policy decisions</title>
       <link>https://www.ecb.europa.eu/press/test.html</link><pubDate>{stamp}</pubDate></item>
       <item><title>Unrelated host</title>
       <link>https://example.invalid/press</link><pubDate>{stamp}</pubDate></item>
       </channel></rss>""".encode()
    monkeypatch.setattr(official_news, "monotonic", lambda: time.monotonic())
    monkeypatch.setattr(official_news, "download", lambda _: rss)
    reader = official_news.OfficialNews()
    first, rows = reader._read(source, now)
    assert first["status"] == "ready"
    assert [row["event_kind"] for row in rows] == ["rates"]
    base = time.monotonic()

    def unavailable(url):
        raise URLError(url)

    monkeypatch.setattr(official_news, "download", unavailable)
    monkeypatch.setattr(official_news, "monotonic", lambda: base + 180)
    failure, rows = reader._read(source, now + timedelta(minutes=3))
    assert failure["status"] == "stale" and rows[0]["source_state"] == "stale"
    monkeypatch.setattr(official_news, "monotonic", lambda: base + 90_000)
    failure, rows = reader._read(source, now + timedelta(hours=25))
    assert failure["status"] == "unavailable" and rows == []
