"""Static exchange holiday and early-close calendars (2026-2027), fail-closed.

Dates are compiled from the exchanges' published 2026/2027 calendars as known when
this release was written. They are NOT fetched or verified at runtime against
official notices: ``verified_against_official_notice`` stays False and the panel
says so. Outside the covered years every session is treated as closed
(``calendar_coverage_expired``) instead of guessing.

Unscheduled closures (state mourning, outages) are not modeled; the operator uses
the per-market stop for those.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

COVERAGE_START = date(2026, 1, 1)
COVERAGE_END = date(2027, 12, 31)


@dataclass(frozen=True, slots=True)
class ExchangeCalendar:
    calendar_id: str
    holidays: frozenset[date]
    early_closes: dict[date, time]
    verified_against_official_notice: bool = False

    def covered(self, day: date) -> bool:
        return COVERAGE_START <= day <= COVERAGE_END

    def status(self, day: date) -> tuple[bool, str, time | None]:
        """(trading day?, reason, early close time or None)."""
        if not self.covered(day):
            return False, "calendar_coverage_expired", None
        if day in self.holidays:
            return False, "exchange_holiday", None
        return True, "trading_day", self.early_closes.get(day)

    def describe(self) -> dict:
        return {
            "calendar_id": self.calendar_id,
            "coverage": [COVERAGE_START.isoformat(), COVERAGE_END.isoformat()],
            "holidays": len(self.holidays),
            "early_closes": len(self.early_closes),
            "verified_against_official_notice": self.verified_against_official_notice,
        }


def _d(*items: str) -> frozenset[date]:
    return frozenset(date.fromisoformat(i) for i in items)


US_EQUITIES = ExchangeCalendar(
    "us_equities_nyse_nasdaq",
    _d(
        # 2026
        "2026-01-01",
        "2026-01-19",
        "2026-02-16",
        "2026-04-03",
        "2026-05-25",
        "2026-06-19",
        "2026-07-03",
        "2026-09-07",
        "2026-11-26",
        "2026-12-25",
        # 2027
        "2027-01-01",
        "2027-01-18",
        "2027-02-15",
        "2027-03-26",
        "2027-05-31",
        "2027-06-18",
        "2027-07-05",
        "2027-09-06",
        "2027-11-25",
        "2027-12-24",
    ),
    {
        date(2026, 11, 27): time(13, 0),
        date(2026, 12, 24): time(13, 0),
        date(2027, 11, 26): time(13, 0),
    },
)

XETRA = ExchangeCalendar(
    "xetra_frankfurt",
    _d(
        "2026-01-01",
        "2026-04-03",
        "2026-04-06",
        "2026-05-01",
        "2026-12-24",
        "2026-12-25",
        "2026-12-31",
        "2027-01-01",
        "2027-03-26",
        "2027-03-29",
        "2027-12-24",
        "2027-12-31",
    ),
    {},
)

BIST = ExchangeCalendar(
    "borsa_istanbul",
    _d(
        "2026-01-01",
        "2026-03-20",  # Ramazan Bayramı
        "2026-04-23",
        "2026-05-01",
        "2026-05-19",
        "2026-05-27",  # Kurban Bayramı
        "2026-05-28",
        "2026-05-29",
        "2026-07-15",
        "2026-10-29",
        "2027-01-01",
        "2027-03-09",  # Ramazan Bayramı
        "2027-03-10",
        "2027-03-11",
        "2027-04-23",
        "2027-05-17",  # Kurban Bayramı
        "2027-05-18",
        "2027-05-19",
        "2027-07-15",
        "2027-08-30",
        "2027-10-29",
    ),
    {
        # Arife / eve half days.
        date(2026, 3, 19): time(12, 30),
        date(2026, 5, 26): time(12, 30),
        date(2026, 10, 28): time(12, 30),
        date(2027, 3, 8): time(12, 30),
        date(2027, 10, 28): time(12, 30),
    },
)

CALENDARS: dict[str, ExchangeCalendar] = {
    "nasdaq": US_EQUITIES,
    "nyse": US_EQUITIES,
    "xetra": XETRA,
    "bist": BIST,
}


def session_window(
    market_id: str, tz: ZoneInfo, day: date, open_: time, close: time
) -> tuple[datetime, datetime] | None:
    """Regular session (open, close) for ``day`` in UTC-aware datetimes, or None."""
    calendar = CALENDARS.get(market_id)
    if calendar is not None:
        trading, _, early = calendar.status(day)
        if not trading:
            return None
        if early is not None:
            close = min(close, early)
    return datetime.combine(day, open_, tzinfo=tz), datetime.combine(day, close, tzinfo=tz)


def last_close_before(
    market_id: str,
    tz: ZoneInfo,
    at: datetime,
    open_: time,
    close: time,
    weekdays: tuple[int, ...],
    max_days: int = 10,
) -> datetime | None:
    """Most recent regular-session close at or before ``at``; None if not determinable."""
    day = at.astimezone(tz).date()
    for _ in range(max_days):
        if day.weekday() in weekdays:
            window = session_window(market_id, tz, day, open_, close)
            if window is not None and window[1] <= at:
                return window[1]
            calendar = CALENDARS.get(market_id)
            if calendar is not None and not calendar.covered(day):
                return None
        day -= timedelta(days=1)
    return None


__all__ = ["CALENDARS", "ExchangeCalendar", "last_close_before", "session_window"]
