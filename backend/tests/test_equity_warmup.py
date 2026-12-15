"""Equity SMA20/50 warmup from the V131 snapshot + current update bars (fixtures)."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from alodbe.core.clock import FixedClock
from alodbe.markets.calendars import CALENDARS
from alodbe.services import build_services

D = Decimal
NOW = datetime(2026, 12, 15, 9, 0, tzinfo=UTC)  # XETRA in session
LAST = date(2026, 12, 14)


def _days(market_id: str, last: date, n: int) -> list[date]:
    out: list[date] = []
    day = last
    while len(out) < n:
        if day.weekday() < 5 and day not in CALENDARS[market_id].holidays:
            out.append(day)
        day -= timedelta(days=1)
    return list(reversed(out))


def _setup(settings, v131_shift: str = "0"):
    days = _days("xetra", LAST, 90)
    closes = {d: D(100) + D(i) / 2 for i, d in enumerate(days)}
    root = settings.data_dir / "csv" / "xetra"
    root.mkdir(parents=True, exist_ok=True)
    recent = days[-10:]
    lines = ["open_time,open,high,low,close,volume"]
    lines += [
        f"{d}T00:00:00Z,{closes[d]},{closes[d] + 1},{closes[d] - 1},{closes[d]},1000"
        for d in recent
    ]
    (root / "SAP_1d.csv").write_text("\n".join(lines) + "\n")
    history = settings.data_dir / "history"
    history.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(history / "v131.sqlite3") as conn:
        conn.execute(
            "CREATE TABLE bars (market TEXT, venue TEXT, instrument_id TEXT, interval TEXT, "
            "opened_utc INTEGER, open TEXT, high TEXT, low TEXT, close TEXT, volume TEXT, "
            "source TEXT, fetched_utc INTEGER)"
        )
        for d in days[:-7]:  # overlaps the first three update days
            c = closes[d] * (1 + D(v131_shift))
            ts = int(datetime(d.year, d.month, d.day, tzinfo=UTC).timestamp())
            conn.execute(
                "INSERT INTO bars VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    "XETRA",
                    "XETR",
                    "XETR:SAP",
                    "1d",
                    ts,
                    str(c),
                    str(c + 1),
                    str(c - 1),
                    str(c),
                    "1000",
                    "fixture",
                    0,
                ),
            )
    return replace(settings, auto_paper_universe=("xetra=SAP",))


@pytest.mark.parametrize("wait_catalog", [False, True])
def test_v131_history_warms_up_sma_with_current_update_bars(settings, wait_catalog):
    settings = _setup(settings)
    services = build_services(settings, clock=FixedClock(NOW))
    try:
        if wait_catalog:
            services.history_catalog.wait(10)
            assert services.history_catalog.ready()
        signals = services.auto.get("xetra").automation.signals
        sig = signals.signal("SAP", NOW)
        assert sig.direction == "long", sig
        assert sig.reason == "SMA20_ABOVE_SMA50:csv_xetra+v131_xetra_warmup"
        assert sig.signal_at.date() == LAST
    finally:
        services.close()


def test_splice_mismatch_between_sources_is_held_for_review(settings):
    settings = _setup(settings, v131_shift="0.10")  # e.g. unadjusted vs adjusted prices
    services = build_services(settings, clock=FixedClock(NOW))
    try:
        sig = services.auto.get("xetra").automation.signals.signal("SAP", NOW)
        assert sig.direction == "hold" and sig.reason == "history_splice_mismatch_review_required"
    finally:
        services.close()


def test_without_update_bars_v131_alone_never_makes_a_signal(settings):
    settings = _setup(settings)
    (settings.data_dir / "csv" / "xetra" / "SAP_1d.csv").unlink()
    services = build_services(settings, clock=FixedClock(NOW))
    try:
        sig = services.auto.get("xetra").automation.signals.signal("SAP", NOW)
        assert sig.direction == "hold" and sig.reason == "daily_history_missing"
    finally:
        services.close()


def test_universe_report_shows_history_sources(settings):
    from fastapi.testclient import TestClient

    from alodbe.main import create_app

    settings = _setup(settings)
    with TestClient(create_app(settings=settings)) as client:
        headers = {"Authorization": f"Bearer {settings.access_token}"}
        body = client.get("/api/auto-paper/universe", headers=headers).json()
    row = body["markets"]["xetra"][0]
    assert row["symbol"] == "SAP" and row["v131_instrument"] == "XETR:SAP"
    assert row["sources"]["csv_xetra"]["bars"] == 10
    assert row["sources"]["v131_xetra"]["bars"] == 83
    assert row["warmup_possible"] and row["current_bars_source"]
    assert body["execution_price_source"] is False
