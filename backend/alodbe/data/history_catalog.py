"""ALODBE-owned catalog of the read-only V131 snapshot.

The snapshot has no index ALODBE may add (its bytes are hash-verified and never
written), so every ``WHERE market=? AND venue=?`` on 8.5 million bars was a full
table scan. The catalog is a separate, derived SQLite file under ``<data>/cache``:
one row per contiguous rowid run of each series. It is built once in a background
thread (SQLite releases the GIL while it sorts), keyed by the snapshot's size and
modification time, and rebuilt if either changes. Deleting it is always safe.

With the catalog, adapter health and symbol lists are indexed lookups and a
history read is a handful of ``rowid BETWEEN`` range searches. Until it is ready
callers get ``None`` and fall back to the original (slow, still correct) queries;
the dashboard never waits for the build.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from alodbe.data.base import DataSourceError

CATALOG_SCHEMA = 1
CATALOG_FILENAME = "v131.catalog.sqlite3"

_RUNS_SQL = """
SELECT market, venue, instrument_id, interval,
       MIN(rowid), MAX(rowid), COUNT(*), MIN(opened_utc), MAX(opened_utc)
FROM (
    SELECT rowid, market, venue, instrument_id, interval, opened_utc,
           rowid - ROW_NUMBER() OVER (
               PARTITION BY market, venue, instrument_id, interval ORDER BY rowid
           ) AS grp
    FROM bars
)
GROUP BY market, venue, instrument_id, interval, grp
"""


def _identity(archive: Path) -> dict[str, int] | None:
    try:
        st = archive.stat()
    except OSError:
        return None
    return {"size": st.st_size, "mtime_ns": st.st_mtime_ns}


class V131Catalog:
    def __init__(self, archive: Path, catalog: Path) -> None:
        self.archive = Path(archive)
        self.path = Path(catalog)
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._state = "not_built"
        self._error: str | None = None
        self._ready_identity: dict[str, int] | None = None
        self._last_check = 0.0
        self._load_existing()

    # ------------------------------------------------------------------ state
    def _read_meta(self) -> dict[str, Any] | None:
        if not self.path.is_file():
            return None
        try:
            with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as conn:
                rows = dict(conn.execute("SELECT key, value FROM meta").fetchall())
        except sqlite3.Error:
            return None
        return rows

    def _load_existing(self) -> None:
        meta = self._read_meta()
        identity = _identity(self.archive)
        if (
            meta
            and identity
            and int(meta.get("schema", 0)) == CATALOG_SCHEMA
            and int(meta.get("archive_size", -1)) == identity["size"]
            and int(meta.get("archive_mtime_ns", -1)) == identity["mtime_ns"]
        ):
            self._state = "ready"
            self._ready_identity = identity

    def ready(self) -> bool:
        """True only for a catalog that matches the archive as it is now."""
        with self._lock:
            if self._state != "ready":
                return False
            now = time.monotonic()
            if now - self._last_check < 2.0:
                return True
            self._last_check = now
            if _identity(self.archive) != self._ready_identity:
                self._state = "stale"
                self._ready_identity = None
                return False
            return True

    def status(self) -> dict[str, Any]:
        ready = self.ready()
        meta = self._read_meta() if ready else None
        return {
            "state": "ready" if ready else self._state,
            "error": self._error,
            "path": str(self.path),
            "derived_from_read_only_snapshot": True,
            "series": int(meta["series"]) if meta else None,
            "runs": int(meta["runs"]) if meta else None,
            "bars": int(meta["bars"]) if meta else None,
            "build_seconds": float(meta["build_seconds"]) if meta else None,
        }

    # ------------------------------------------------------------------ build
    def ensure(self, *, background: bool = True) -> None:
        if self.ready() or not self.archive.is_file():
            return
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._state = "building"
            self._error = None
            if not background:
                self._thread = None
            else:
                self._thread = threading.Thread(
                    target=self._build_guarded, name="v131-catalog", daemon=True
                )
                self._thread.start()
                return
        self._build_guarded()

    def wait(self, timeout: float | None = None) -> None:
        thread = self._thread
        if thread is not None:
            thread.join(timeout)

    def _build_guarded(self) -> None:
        try:
            self.build()
        except (sqlite3.Error, OSError, DataSourceError) as exc:
            with self._lock:
                self._state = "error"
                self._error = type(exc).__name__
            return

    def build(self) -> None:
        from alodbe.data.v131_archive import open_read_only, verify_schema

        identity = _identity(self.archive)
        if identity is None:
            raise DataSourceError("v131_snapshot_missing")
        started = time.monotonic()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # A build cut short by a stopped process leaves its own temp file; only one
        # instance runs per data directory, so every earlier temp file is stale.
        for stale in self.path.parent.glob(self.path.name + ".building-*"):
            stale.unlink(missing_ok=True)
        temp = self.path.with_name(self.path.name + f".building-{os.getpid()}")
        try:
            with open_read_only(self.archive) as src, closing(sqlite3.connect(temp)) as out:
                verify_schema(src)
                out.executescript(
                    """
                    PRAGMA journal_mode=OFF;
                    CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                    CREATE TABLE series (
                        id INTEGER PRIMARY KEY,
                        market TEXT NOT NULL, venue TEXT NOT NULL,
                        instrument_id TEXT NOT NULL, interval TEXT NOT NULL,
                        bars INTEGER NOT NULL, first_opened INTEGER, last_opened INTEGER,
                        UNIQUE (market, venue, instrument_id, interval)
                    );
                    CREATE TABLE runs (
                        series_id INTEGER NOT NULL REFERENCES series(id),
                        start_rowid INTEGER NOT NULL, end_rowid INTEGER NOT NULL,
                        bars INTEGER NOT NULL, first_opened INTEGER, last_opened INTEGER,
                        PRIMARY KEY (series_id, start_rowid)
                    ) WITHOUT ROWID;
                    """
                )
                series: dict[tuple, int] = {}
                total = runs = 0
                for m, v, i, iv, lo, hi, n, first, last in src.execute(_RUNS_SQL):
                    key = (m, v, i, iv)
                    sid = series.get(key)
                    if sid is None:
                        sid = out.execute(
                            "INSERT INTO series(market,venue,instrument_id,interval,bars,"
                            "first_opened,last_opened) VALUES(?,?,?,?,0,NULL,NULL)",
                            key,
                        ).lastrowid
                        series[key] = sid
                    out.execute(
                        "INSERT INTO runs VALUES(?,?,?,?,?,?)", (sid, lo, hi, n, first, last)
                    )
                    out.execute(
                        "UPDATE series SET bars=bars+?, "
                        "first_opened=MIN(COALESCE(first_opened,?),?), "
                        "last_opened=MAX(COALESCE(last_opened,?),?) WHERE id=?",
                        (n, first, first, last, last, sid),
                    )
                    total += n
                    runs += 1
                if _identity(self.archive) != identity:
                    raise DataSourceError("v131_snapshot_changed_during_catalog_build")
                meta = {
                    "schema": CATALOG_SCHEMA,
                    "archive_size": identity["size"],
                    "archive_mtime_ns": identity["mtime_ns"],
                    "series": len(series),
                    "runs": runs,
                    "bars": total,
                    "build_seconds": round(time.monotonic() - started, 2),
                }
                out.executemany(
                    "INSERT INTO meta VALUES(?,?)", [(k, str(v)) for k, v in meta.items()]
                )
                out.execute("CREATE INDEX series_market ON series(market, venue, instrument_id)")
                out.commit()
            os.replace(temp, self.path)  # our own derived file, never the snapshot
        finally:
            temp.unlink(missing_ok=True)
        with self._lock:
            self._state = "ready"
            self._ready_identity = identity
            self._last_check = time.monotonic()

    # ---------------------------------------------------------------- lookups
    def _query(self, sql: str, params: tuple) -> list[tuple] | None:
        if not self.ready():
            return None
        try:
            with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as conn:
                return conn.execute(sql, params).fetchall()
        except sqlite3.Error:
            return None

    def has_rows(self, market: str, venue: str) -> bool | None:
        rows = self._query(
            "SELECT 1 FROM series WHERE market=? AND venue=? AND bars>0 LIMIT 1", (market, venue)
        )
        return None if rows is None else bool(rows)

    def symbols(self, market: str, venue: str) -> list[str] | None:
        rows = self._query(
            "SELECT DISTINCT instrument_id FROM series WHERE market=? AND venue=? "
            "ORDER BY instrument_id",
            (market, venue),
        )
        return None if rows is None else [r[0] for r in rows]

    def search_series(
        self, market: str, venue: str, prefix: str, after: str, limit: int, *, min_bars: int = 1
    ) -> list[tuple[str, str]] | None:
        """Search derived metadata only, with a cursor over exact instrument IDs."""
        return self._query(
            "WITH matched AS (SELECT DISTINCT instrument_id FROM series "
            "WHERE market=? AND venue=? AND instrument_id>? AND bars>=? "
            "AND instr(lower(instrument_id), lower(?))=1 "
            "ORDER BY instrument_id LIMIT ?) "
            "SELECT s.instrument_id, s.interval FROM matched m JOIN series s "
            "ON s.market=? AND s.venue=? AND s.instrument_id=m.instrument_id "
            "WHERE s.bars>=? ORDER BY s.instrument_id, s.interval",
            (market, venue, after, min_bars, prefix, limit, market, venue, min_bars),
        )

    def runs(
        self, market: str, venue: str, instrument_id: str, interval: str
    ) -> list[tuple[int, int, int | None, int | None]] | None:
        """Contiguous rowid runs, newest first: (start, end, first_opened, last_opened)."""
        return self._query(
            "SELECT r.start_rowid, r.end_rowid, r.first_opened, r.last_opened FROM runs r "
            "JOIN series s ON s.id=r.series_id WHERE s.market=? AND s.venue=? "
            "AND s.instrument_id=? AND s.interval=? ORDER BY r.start_rowid DESC",
            (market, venue, instrument_id, interval),
        )

    def market_summary(self) -> list[dict[str, Any]] | None:
        rows = self._query(
            "SELECT market, venue, COUNT(DISTINCT instrument_id), SUM(bars), "
            "MIN(first_opened), MAX(last_opened) "
            "FROM series GROUP BY market, venue ORDER BY market, venue",
            (),
        )
        if rows is None:
            return None
        return [
            {
                "market": m,
                "venue": v,
                "instruments": n,
                "bars": b,
                "first_opened": f,
                "last_opened": last,
            }
            for m, v, n, b, f, last in rows
        ]


__all__ = ["CATALOG_FILENAME", "V131Catalog"]
