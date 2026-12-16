"""Permission-gated session batches for the read-only equity research history."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, time, timedelta
from email.utils import parsedate_to_datetime
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

from alodbe.core.clock import Clock
from alodbe.core.db import Database
from alodbe.data.base import AdapterState, DataSourceError, Timeframe
from alodbe.data.equity_updates import (
    EquitySeries,
    EquityUpdatesAdapter,
    decode_update_csv,
    store_update_rows,
)
from alodbe.data.history_catalog import V131Catalog
from alodbe.data.quality import DURATIONS, assess_candles
from alodbe.data.v131_archive import V131ArchiveAdapter
from alodbe.markets.calendars import CALENDARS, session_window
from alodbe.markets.registry import MarketRegistry

log = logging.getLogger(__name__)
TIMEFRAMES = (Timeframe.M5, Timeframe.H1, Timeframe.D1)
MAX_JOBS = 25_000
MAX_PLAN_BYTES = 8 * 1024 * 1024
MAX_BATCH_BYTES = 256 * 1024
REQUEST_INTERVAL = 2
ONE_DAY = timedelta(days=1)
SYMBOL = re.compile(r"[A-Za-z0-9][A-Za-z0-9.:_-]{0,99}")


class SyncError(DataSourceError):
    def __init__(self, code: str, pause_until: datetime | None = None) -> None:
        super().__init__(code)
        self.pause_until = pause_until


@dataclass(frozen=True, slots=True)
class SyncJob:
    series: EquitySeries
    provider_symbol: str
    first_session: date
    publication_delay: timedelta
    archive_instrument_id: str

    def __post_init__(self) -> None:
        if (
            self.series.timeframe not in TIMEFRAMES
            or not SYMBOL.fullmatch(self.provider_symbol)
            or not self.archive_instrument_id.strip()
            or len(self.archive_instrument_id) > 200
            or not CALENDARS[self.series.market_id].covered(self.first_session)
            or not timedelta() <= self.publication_delay <= timedelta(days=2)
        ):
            raise ValueError("equity_sync_invalid_job")

    @property
    def key(self) -> tuple[str, str, str]:
        return self.series.market_id, self.series.instrument_id, self.series.timeframe.value


@dataclass(frozen=True, slots=True)
class Feed:
    url: str
    source_id: str
    permission_ref: str
    approved_until: date
    min_request_spacing_seconds: int = REQUEST_INTERVAL

    def __post_init__(self) -> None:
        target = urlsplit(self.url)
        if (
            target.scheme != "https"
            or not target.hostname
            or target.username is not None
            or target.password is not None
            or target.query
            or target.fragment
            or any(c.isspace() for c in self.url)
            or not REQUEST_INTERVAL <= self.min_request_spacing_seconds <= 3600
        ):
            raise ValueError("equity_sync_invalid_https_endpoint")
        EquitySeries("bist", "validation", Timeframe.M5, self.source_id, self.permission_ref, "raw")

    @property
    def host(self) -> str:
        return urlsplit(self.url).hostname.lower()


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _retry_at(raw: str, now: datetime) -> datetime:
    try:
        server_time = (
            now + timedelta(seconds=int(raw))
            if raw.isascii() and raw.isdigit()
            else parsedate_to_datetime(raw)
        )
        return max(now + timedelta(minutes=1), server_time.astimezone(UTC))
    except OverflowError:
        return datetime.max.replace(tzinfo=UTC)
    except (TypeError, ValueError):
        return now + timedelta(minutes=1)


def fetch_csv(feed: Feed, job: SyncJob, opens: tuple[datetime, ...], now: datetime) -> bytes:
    params = {
        "market": job.series.market_id,
        "symbol": job.provider_symbol,
        "timeframe": job.series.timeframe.value,
        "price_basis": job.series.price_basis,
        "opens": ",".join(str(int(stamp.timestamp())) for stamp in opens),
    }
    request = Request(feed.url + "?" + urlencode(params), headers={"Accept": "text/csv"})
    try:
        with build_opener(_NoRedirect()).open(request, timeout=5) as response:
            if any(
                response.headers.get(f"X-ALODBE-{key}") != params[key]
                for key in ("market", "symbol", "timeframe", "price_basis")
            ):
                raise SyncError("equity_sync_response_identity_mismatch")
            return response.read(MAX_BATCH_BYTES + 1)
    except HTTPError as exc:
        with exc:
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            if exc.code in (401, 403):
                raise SyncError(
                    "equity_sync_access_denied", datetime.max.replace(tzinfo=UTC)
                ) from exc
            pause = _retry_at(retry_after or "", now) if exc.code == 429 or retry_after else None
            raise SyncError(f"equity_sync_http_{exc.code}", pause) from exc
    except (OSError, HTTPException) as exc:
        raise SyncError("equity_sync_source_unavailable") from exc


def load_sync_plan(path: Path) -> tuple[Feed, tuple[SyncJob, ...]]:
    with path.open("rb") as stream:
        raw = stream.read(MAX_PLAN_BYTES + 1)
    if len(raw) > MAX_PLAN_BYTES:
        raise ValueError("equity_sync_plan_too_large")
    data = json.loads(raw)
    if (
        data.get("schema") != "alodbe.equity_sync.v1"
        or data.get("approved_for_automation") is not True
    ):
        raise ValueError("equity_sync_permission_unverified")
    feed = Feed(
        data["endpoint"],
        data["source_id"],
        data["permission_ref"],
        date.fromisoformat(data["approved_until_utc"]),
        data.get("min_request_spacing_seconds", REQUEST_INTERVAL),
    )
    jobs = tuple(
        SyncJob(
            EquitySeries(
                row["market"],
                row["instrument_id"],
                Timeframe(row["timeframe"]),
                feed.source_id,
                feed.permission_ref,
                row["price_basis"],
            ),
            row["provider_symbol"],
            date.fromisoformat(row["first_session"]),
            timedelta(seconds=row["publication_delay_seconds"]),
            row["archive_instrument_id"],
        )
        for row in data["jobs"]
    )
    if not 1 <= len(jobs) <= MAX_JOBS or len({job.key for job in jobs}) != len(jobs):
        raise ValueError("equity_sync_invalid_plan_jobs")
    return feed, jobs


class EquitySync:
    """Runs one session per turn, using an immutable operator-approved job plan."""

    def __init__(
        self,
        db: Database,
        clock: Clock,
        feed: Feed,
        jobs: tuple[SyncJob, ...],
        archives: dict[str, V131ArchiveAdapter],
        fetch: Callable[[Feed, SyncJob, tuple[datetime, ...], datetime], bytes] = fetch_csv,
        *,
        catalog: V131Catalog | None = None,
    ) -> None:
        self.db, self.clock, self.feed, self.jobs = db, clock, feed, jobs
        self.archives, self.fetch, self.catalog = archives, fetch, catalog
        self.markets = MarketRegistry()
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="equity-history-sync", daemon=True)
        self._thread.start()

    def stop(self) -> bool:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=6)
        return self._thread is None or not self._thread.is_alive()

    def _run(self) -> None:
        while not self._stop.is_set():
            for job in self.jobs:
                if self._stop.is_set():
                    return
                try:
                    status = self.sync(job)
                except Exception:
                    log.error("equity history sync failed to persist state")
                    status = "error"
                if status in ("imported", "error") and self._stop.wait(
                    self.feed.min_request_spacing_seconds
                ):
                    return
            self._stop.wait(30)

    def status(self, market: str) -> dict:
        jobs = sum(job.series.market_id == market for job in self.jobs)
        with self.db.connection() as conn:
            summary = conn.execute(
                "SELECT MAX(last_attempt_utc), COUNT(*) FILTER (WHERE last_error IS NOT NULL) "
                "FROM equity_sync_state WHERE market_id=?",
                (market,),
            ).fetchone()
            pause = conn.execute(
                "SELECT next_attempt_utc FROM equity_sync_source_pause WHERE host=?",
                (self.feed.host,),
            ).fetchone()
        now = self.clock.now()
        state = "READY"
        reason = None
        if not jobs or now.date() > self.feed.approved_until:
            state = "BLOCKED"
            reason = "equity_sync_no_jobs" if not jobs else "equity_sync_permission_expired"
        elif self.catalog is not None and not self.catalog.ready():
            state = "BLOCKED"
            reason = "equity_sync_archive_catalog_unavailable"
        elif self.archives[market].health().state is AdapterState.ERROR:
            state = "BLOCKED"
            reason = "equity_sync_archive_unavailable"
        elif pause and datetime.fromisoformat(pause[0]) > now:
            state = "BACKOFF"
        return {
            "status": state,
            "reason": reason,
            "jobs": jobs,
            "running": self._thread is not None and self._thread.is_alive(),
            "last_attempt_utc": summary[0],
            "failed_series": summary[1],
            "execution_allowed": False,
        }

    def sync(self, job: SyncJob) -> str:
        with self._lock:
            return self._sync(job)

    def _sync(self, job: SyncJob) -> str:
        now = self.clock.now().astimezone(UTC)
        series = job.series
        if now.date() > self.feed.approved_until or (series.source_id, series.permission_ref) != (
            self.feed.source_id,
            self.feed.permission_ref,
        ):
            return "permission_blocked"
        if self.catalog is not None and not self.catalog.ready():
            return "archive_blocked"
        with self.db.connection() as conn:
            state = conn.execute(
                "SELECT * FROM equity_sync_state WHERE market_id=? AND instrument_id=? "
                "AND timeframe=?",
                job.key,
            ).fetchone()
            pause = conn.execute(
                "SELECT next_attempt_utc FROM equity_sync_source_pause WHERE host=?",
                (self.feed.host,),
            ).fetchone()
        if pause and datetime.fromisoformat(pause[0]) > now:
            return "backoff"
        fingerprint = hashlib.sha256(repr((self.feed.url, job)).encode("utf-8")).hexdigest()
        if state and state["job_sha256"] != fingerprint:
            return "job_changed"
        if (
            state
            and state["next_attempt_utc"]
            and datetime.fromisoformat(state["next_attempt_utc"]) > now
        ):
            return "backoff"
        day = date.fromisoformat(state["next_session"]) if state else job.first_session
        spec = self.markets.get(series.market_id).spec
        session = spec.session
        tz = ZoneInfo(spec.timezone)
        calendar = CALENDARS[series.market_id]
        while calendar.covered(day):
            window = session_window(series.market_id, tz, day, session.open, session.close)
            if window and day.weekday() in session.weekdays:
                break
            day += ONE_DAY
        else:
            return "calendar_blocked"
        start, end = (stamp.astimezone(UTC) for stamp in window)
        duration = DURATIONS[series.timeframe]
        daily = series.timeframe is Timeframe.D1
        if daily:
            opens = (datetime.combine(day, time.min, tzinfo=UTC),)
        else:
            count = (end - start - timedelta(microseconds=1)) // duration + 1
            opens = tuple(start + i * duration for i in range(count))

        def close_at(stamp: datetime) -> datetime:
            return end if daily else min(stamp + duration, end)

        cutoff = now - job.publication_delay
        due = {stamp for stamp in opens if close_at(stamp) <= cutoff}
        if not due:
            return "waiting"
        complete = len(due) == len(opens)
        try:
            missing = self._missing(job, opens, end, due)
            if not missing and not complete:
                return "waiting"
            candles, sha, quality_json = [], "", None
            if missing:
                raw = self.fetch(self.feed, job, missing, now)
                if len(raw) > MAX_BATCH_BYTES:
                    raise SyncError("equity_sync_batch_too_large")
                candles, sha = decode_update_csv(raw, series)
                quality = assess_candles(
                    candles,
                    series.instrument_id,
                    series.timeframe,
                    cutoff,
                    close_at=close_at,
                )
                if (
                    not quality.structurally_valid
                    or tuple(bar.open_time.astimezone(UTC) for bar in candles) != missing
                ):
                    raise SyncError("equity_sync_missing_or_unexpected_bars")
                quality_json = json.dumps(asdict(quality))
            if self._stop.is_set():
                return "stopped"
            with self.db.transaction() as conn:
                if candles:
                    store_update_rows(conn, series, candles, sha, self.clock.now(), apply=True)
                next_session = day + ONE_DAY if complete else day
                self._save(conn, job, fingerprint, next_session, now, quality=quality_json)
            return "imported" if missing else "covered"
        except DataSourceError as exc:
            if self._stop.is_set():
                return "stopped"
            failures = min(16, (state["consecutive_errors"] if state else 0) + 1)
            retry = self.clock.now() + timedelta(seconds=min(3600, 15 * 2 ** (failures - 1)))
            pause_until = exc.pause_until if isinstance(exc, SyncError) else None
            if pause_until is not None:
                retry = max(retry, pause_until)
            with self.db.transaction() as conn:
                if pause_until is not None:
                    conn.execute(
                        "INSERT INTO equity_sync_source_pause VALUES(?,?) "
                        "ON CONFLICT(host) DO UPDATE SET next_attempt_utc="
                        "MAX(next_attempt_utc,excluded.next_attempt_utc)",
                        (self.feed.host, pause_until.isoformat()),
                    )
                self._save(conn, job, fingerprint, day, now, retry, failures, str(exc))
            return "error"

    def _missing(
        self, job: SyncJob, opens: tuple[datetime, ...], end: datetime, due: set[datetime]
    ) -> tuple[datetime, ...]:
        series = job.series
        start = opens[0]
        daily = series.timeframe is Timeframe.D1
        archive = self.archives[series.market_id].fetch_candles(
            job.archive_instrument_id,
            series.timeframe,
            start,
            end - timedelta(microseconds=1),
            limit=len(opens) + 1,
        )
        updates = EquityUpdatesAdapter(self.db, series.market_id).fetch_candles(
            series.instrument_id,
            series.timeframe,
            start,
            end - timedelta(microseconds=1),
            limit=len(opens) + 1,
        )
        existing = {bar.open_time.astimezone(UTC) for bar in [*archive, *updates]}
        if daily and existing:
            if len(archive) > 1 or len(updates) > 1:
                raise SyncError("equity_sync_daily_alignment_conflict")
            return ()
        if existing - set(opens):
            raise SyncError("equity_sync_intraday_alignment_conflict")
        return tuple(stamp for stamp in opens if stamp in due and stamp not in existing)

    @staticmethod
    def _save(
        conn,
        job,
        fingerprint,
        day,
        now,
        retry=None,
        failures=0,
        error=None,
        quality=None,
    ) -> None:
        conn.execute(
            "INSERT INTO equity_sync_state VALUES(?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(market_id,instrument_id,timeframe) DO UPDATE SET "
            "next_session=excluded.next_session,last_attempt_utc=excluded.last_attempt_utc,"
            "next_attempt_utc=excluded.next_attempt_utc,consecutive_errors=excluded.consecutive_errors,"
            "last_error=excluded.last_error,quality_json=COALESCE(excluded.quality_json,quality_json)",
            (
                *job.key,
                fingerprint,
                day.isoformat(),
                now.isoformat(),
                retry.isoformat() if retry is not None else None,
                failures,
                error,
                quality,
            ),
        )
