import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest

from alodbe.core.clock import FixedClock
from alodbe.data.base import Timeframe
from alodbe.data.equity_sync import EquitySync, Feed, SyncError, SyncJob, _retry_at
from alodbe.data.equity_updates import EquitySeries, EquityUpdatesAdapter
from alodbe.data.v131_archive import V131_MARKETS, V131ArchiveAdapter


def dt(value: str) -> datetime:
    return datetime.fromisoformat(value).replace(tzinfo=UTC)


def body(opens):
    return (
        "open_time,open,high,low,close,volume\n"
        + "".join(f"{stamp.isoformat()},10,12,9,11,100\n" for stamp in opens)
    ).encode()


@pytest.fixture
def archive(tmp_path):
    path = tmp_path / "v131.sqlite3"
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute(
            "CREATE TABLE bars (market TEXT, venue TEXT, instrument_id TEXT, interval TEXT, "
            "opened_utc INTEGER, open TEXT, high TEXT, low TEXT, close TEXT, volume TEXT, "
            "source TEXT, fetched_utc INTEGER)"
        )
    return path


@pytest.fixture
def feed():
    return Feed("https://fixture.example/candles", "fixture", "test-only", date(2026, 12, 31))


def job(feed, market="nasdaq", frame=Timeframe.M5, start=date(2026, 3, 9)):
    return SyncJob(
        EquitySeries(market, "INSTRUMENT", frame, feed.source_id, feed.permission_ref, "raw"),
        "TEST",
        start,
        timedelta(minutes=15),
        "LEGACY:TEST",
    )


@pytest.mark.parametrize(
    ("market", "frame", "opening", "bar_count"),
    [
        ("bist", Timeframe.M5, "2026-03-09T07:00", 96),
        ("nasdaq", Timeframe.M5, "2026-03-09T13:30", 78),
        ("nyse", Timeframe.H1, "2026-03-09T13:30", 7),
        ("xetra", Timeframe.D1, "2026-03-09T00:00", 1),
    ],
)
def test_fetches_only_missing_session_slots_and_resumes(
    services,
    archive,
    feed,
    market,
    frame,
    opening,
    bar_count,
):
    target = job(feed, market, frame)
    first = dt(opening)
    arch_market, venue = V131_MARKETS[market]
    with closing(sqlite3.connect(archive)) as conn, conn:
        conn.execute(
            "INSERT INTO bars VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                arch_market,
                venue,
                "LEGACY:TEST",
                frame.value,
                int(first.timestamp()),
                "10",
                "12",
                "9",
                "11",
                "100",
                "fixture",
                int(first.timestamp()),
            ),
        )
    original = archive.read_bytes()
    clock = FixedClock(dt("2026-03-09T23:00"))
    archives = {market: V131ArchiveAdapter(archive, market)}
    requests = []

    def fetch(_feed, selected, opens, _now):
        assert selected == target
        requests.append(opens)
        return body(opens)

    sync = EquitySync(services.db, clock, feed, (target,), archives, fetch)
    assert sync.sync(target) == ("imported" if bar_count > 1 else "covered")
    if bar_count > 1:
        assert len(requests) == 1 and len(requests[0]) == bar_count - 1
        assert first not in requests[0]
    else:
        assert requests == []
    adapter = EquityUpdatesAdapter(services.db, market)
    assert len(adapter.fetch_candles("INSTRUMENT", frame)) == bar_count - 1
    restarted = EquitySync(services.db, clock, feed, (target,), archives, fetch)
    assert restarted.sync(target) == "waiting"
    assert archive.read_bytes() == original
    assert not services.quotes.is_configured(market)


def test_holiday_early_close_publication_delay_and_invalid_batch(services, archive, feed):
    target = job(feed, frame=Timeframe.H1, start=date(2026, 11, 26))
    clock = FixedClock(dt("2026-11-27T15:44"))
    calls = []

    def incomplete(_feed, _job, opens, _now):
        calls.append(opens)
        return body(opens[:-1])

    archives = {"nasdaq": V131ArchiveAdapter(archive, "nasdaq")}
    sync = EquitySync(services.db, clock, feed, (target,), archives, incomplete)
    assert sync.sync(target) == "waiting"
    assert not calls
    clock.set(dt("2026-11-27T18:15"))
    assert sync.sync(target) == "error"
    assert calls == [
        (
            dt("2026-11-27T14:30"),
            dt("2026-11-27T15:30"),
            dt("2026-11-27T16:30"),
            dt("2026-11-27T17:30"),
        )
    ]
    assert EquityUpdatesAdapter(services.db, "nasdaq").list_symbols() == []
    with services.db.connection() as conn:
        row = conn.execute("SELECT next_session,last_error FROM equity_sync_state").fetchone()
        assert tuple(row) == ("2026-11-27", "equity_sync_missing_or_unexpected_bars")
    assert sync.sync(target) == "backoff"
    clock.set(dt("2026-11-27T18:16"))
    restarted = EquitySync(
        services.db, clock, feed, (target,), archives, lambda _f, _j, opens, _t: body(opens)
    )
    assert restarted.sync(target) == "imported"


def test_permission_and_host_retry_after_prevent_fetch_across_markets(services, archive, feed):
    targets = (job(feed), job(feed, "nyse"))
    clock = FixedClock(dt("2026-03-09T23:00"))
    archives = {market: V131ArchiveAdapter(archive, market) for market in ("nasdaq", "nyse")}
    attempts = []

    def limited(_feed, selected, _opens, now):
        attempts.append(selected.key)
        raise SyncError("equity_sync_http_429", _retry_at("Wed, 11 Mar 2026 00:00:00 GMT", now))

    expired = replace(feed, approved_until=date(2026, 3, 8))
    assert (
        EquitySync(services.db, clock, expired, targets, archives, limited).sync(targets[0])
        == "permission_blocked"
    )
    assert not attempts
    assert (
        EquitySync(services.db, clock, feed, targets, archives, limited).sync(targets[0]) == "error"
    )
    assert (
        EquitySync(services.db, clock, feed, targets, archives, limited).sync(targets[1])
        == "backoff"
    )
    assert attempts == [targets[0].key]


def test_unconfigured_sync_route_reports_blocked_for_all_equities(client):
    response = client.get("/api/data/equity-sync")
    assert response.status_code == 200
    assert set(response.json()) == {"bist", "nasdaq", "nyse", "xetra"}
    assert all(
        entry["status"] == "BLOCKED" and not entry["execution_allowed"]
        for entry in response.json().values()
    )


def test_intraday_sync_waits_for_publication_and_resumes_same_session(services, archive, feed):
    target = job(feed)
    clock = FixedClock(dt("2026-03-09T13:49"))
    archives = {"nasdaq": V131ArchiveAdapter(archive, "nasdaq")}
    requests = []

    def fetch(_feed, _selected, opens, _now):
        requests.append(opens)
        return body(opens)

    sync = EquitySync(services.db, clock, feed, (target,), archives, fetch)
    assert sync.sync(target) == "waiting"
    clock.set(dt("2026-03-09T13:50"))
    assert sync.sync(target) == "imported"
    assert sync.sync(target) == "waiting"
    clock.set(dt("2026-03-09T13:55"))
    assert (
        EquitySync(services.db, clock, feed, (target,), archives, fetch).sync(target) == "imported"
    )
    assert requests == [(dt("2026-03-09T13:30"),), (dt("2026-03-09T13:35"),)]
