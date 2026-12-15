"""Bounded opt-in Solana observation collector. This service has no order interface."""

from __future__ import annotations

import logging
import re
import threading
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from alodbe.core.clock import Clock
from alodbe.core.db import Database
from alodbe.data.base import DataSourceError
from alodbe.data.solana_observations import PoolObservation, SolanaPoolObservations
from alodbe.markets.bealod_strategy import (
    LEGACY_BUDGET_USD,
    MAX_OBSERVATIONS,
    MAX_OPEN_POSITIONS,
    STRATEGY_ID,
    ObservationDecision,
    assess,
    pool_key,
)

log = logging.getLogger(__name__)
MAX_WATCHES = 10
POLL_SECONDS = 10
MINT_COOLDOWN_SECONDS = 60
SAMPLE_RETENTION = timedelta(days=1)
_ADDRESS = re.compile(r"[1-9A-HJ-NP-Za-km-z]{32,44}")


def _utc(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="microseconds")


@dataclass(frozen=True, slots=True)
class Watch:
    mint: str
    pair_address: str
    quote_mint: str

    def __post_init__(self) -> None:
        if not all(_ADDRESS.fullmatch(v) for v in self.key) or self.mint == self.quote_mint:
            raise ValueError("invalid_bealod_watch_identity")

    @property
    def key(self) -> tuple[str, str, str]:
        return self.mint, self.pair_address, self.quote_mint


def parse_watches(raw: tuple[str, ...]) -> tuple[Watch, ...]:
    if len(raw) > MAX_WATCHES:
        raise ValueError("bealod_watchlist_limit")
    watches = []
    for item in raw:
        parts = item.split(":")
        if len(parts) != 3:
            raise ValueError("bealod_watch_requires_mint_pair_quote")
        watches.append(Watch(*parts))
    if len({w.mint for w in watches}) != len(watches):
        raise ValueError("duplicate_bealod_watch_mint")
    return tuple(watches)


class BealodShadow:
    def __init__(
        self,
        db: Database,
        clock: Clock,
        provider: SolanaPoolObservations | None,
        watches: tuple[Watch, ...] = (),
        auto_scan: bool = False,
        dynamic_watchlist: bool = False,
    ) -> None:
        if auto_scan and (provider is None or not (watches or dynamic_watchlist)):
            raise ValueError("bealod_auto_scan_requires_approved_source_and_watchlist")
        self._db = db
        self._clock = clock
        self._provider = provider
        self._watches = watches
        self._auto_scan = auto_scan
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def watches(self) -> tuple[Watch, ...]:
        return self._watches

    def set_watches(self, watches: tuple[Watch, ...]) -> None:
        """Replace the watched pools (dynamic watchlist). One tuple swap, no partial state."""
        if len(watches) > MAX_WATCHES or len({w.mint for w in watches}) != len(watches):
            raise ValueError("bealod_watchlist_limit")
        self._watches = tuple(watches)

    def start(self) -> None:
        if not self._auto_scan or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="bealod-shadow", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=8)
            if self._thread.is_alive():
                log.warning("BEALOD observation request has not returned during shutdown")

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.scan_once()
            except Exception:
                log.exception("BEALOD observation cycle failed")
            self._stop.wait(POLL_SECONDS)

    def _reserve(self, now: datetime) -> Watch | None:
        stamp = _utc(now)
        global_cutoff = _utc(now - timedelta(seconds=POLL_SECONDS))
        mint_cutoff = _utc(now - timedelta(seconds=MINT_COOLDOWN_SECONDS))
        with self._db.transaction() as conn:
            if conn.execute(
                "SELECT 1 FROM bealod_shadow_attempts WHERE attempted_utc>? LIMIT 1",
                (global_cutoff,),
            ).fetchone():
                return None
            attempts = {
                r["mint"]: r["attempted_utc"]
                for r in conn.execute("SELECT mint,attempted_utc FROM bealod_shadow_attempts")
            }
            due = [w for w in self.watches() if attempts.get(w.mint, "") <= mint_cutoff]
            if not due:
                return None
            watch = min(due, key=lambda w: attempts.get(w.mint, ""))
            conn.execute(
                "INSERT INTO bealod_shadow_attempts(mint,attempted_utc,status) VALUES(?,?,?) "
                "ON CONFLICT(mint) DO UPDATE SET attempted_utc=excluded.attempted_utc,"
                "status=excluded.status",
                (watch.mint, stamp, "PENDING"),
            )
            conn.execute(
                "DELETE FROM bealod_shadow_samples WHERE retrieved_utc<?",
                (_utc(now - SAMPLE_RETENTION),),
            )
            conn.execute(
                "DELETE FROM bealod_shadow_attempts WHERE attempted_utc<?",
                (_utc(now - SAMPLE_RETENTION),),
            )
            return watch

    def scan_once(self) -> str:
        if self._provider is None or self._stop.is_set():
            return "DISABLED"
        now = self._clock.now()
        watch = self._reserve(now)
        if watch is None:
            return "NOT_DUE"
        status = "NO_MATCHING_POOL"
        sample = None
        try:
            observations = self._provider.observe(watch.mint)
            matching = [p for p in observations if pool_key(p) == watch.key]
            if len(matching) == 1:
                candidate = matching[0]
                price = candidate.price_usd
                if (
                    price is not None
                    and price.is_finite()
                    and price > 0
                    and not candidate.executable
                    and candidate.source_id == "dexscreener_solana_pools"
                    and candidate.retrieved_at.utcoffset() is not None
                    and now <= candidate.retrieved_at <= self._clock.now()
                ):
                    sample = candidate
                    status = "OBSERVED"
                else:
                    status = "INVALID_OBSERVATION"
        except DataSourceError:
            status = "SOURCE_UNAVAILABLE"
        if self._stop.is_set():
            return "STOPPED"
        with self._db.transaction() as conn:
            # Another worker may have reserved the same mint during a slow request.
            # Never let an old result overwrite a newer attempt.
            attempt = conn.execute(
                "SELECT attempted_utc FROM bealod_shadow_attempts WHERE mint=?", (watch.mint,)
            ).fetchone()
            if attempt is None or attempt[0] != _utc(now):
                return "SUPERSEDED"
            if sample is not None:
                conn.execute(
                    "INSERT OR IGNORE INTO bealod_shadow_samples VALUES(?,?,?,?,?,?)",
                    (
                        *watch.key,
                        _utc(sample.retrieved_at),
                        str(sample.price_usd),
                        str(sample.liquidity_usd) if sample.liquidity_usd is not None else None,
                    ),
                )
            conn.execute(
                "UPDATE bealod_shadow_attempts SET status=? WHERE mint=?",
                (status, watch.mint),
            )
        return status

    def status(self) -> dict:
        now = self._clock.now()
        results = []
        with self._db.connection() as conn:
            conn.execute("BEGIN")
            for watch in self.watches():
                rows = conn.execute(
                    "SELECT * FROM bealod_shadow_samples WHERE mint=? AND pair_address=? "
                    "AND quote_mint=? ORDER BY retrieved_utc DESC LIMIT ?",
                    (*watch.key, MAX_OBSERVATIONS),
                ).fetchall()
                samples = [
                    PoolObservation(
                        *watch.key,
                        Decimal(r["price_usd"]),
                        None,
                        Decimal(r["liquidity_usd"]) if r["liquidity_usd"] is not None else None,
                        datetime.fromisoformat(r["retrieved_utc"]),
                    )
                    for r in reversed(rows)
                ]
                attempt = conn.execute(
                    "SELECT attempted_utc,status FROM bealod_shadow_attempts WHERE mint=?",
                    (watch.mint,),
                ).fetchone()
                if self._provider is None:
                    decision = ObservationDecision("HOLD", "SOURCE_NOT_CONFIGURED", len(samples))
                elif (
                    attempt is None
                    or attempt["status"] != "OBSERVED"
                    or not samples
                    or _utc(samples[-1].retrieved_at) < attempt["attempted_utc"]
                ):
                    decision = ObservationDecision(
                        "HOLD", "NO_SUCCESSFUL_LATEST_SCAN", len(samples)
                    )
                else:
                    decision = assess(samples, now)
                results.append(
                    {
                        **asdict(watch),
                        "attempt": dict(attempt) if attempt is not None else None,
                        "decision": asdict(decision),
                    }
                )
        return {
            "strategy": STRATEGY_ID,
            "mode": "observation_only",
            "auto_scan_requested": self._auto_scan,
            "worker_running": self._thread is not None and self._thread.is_alive(),
            "source_configured": self._provider is not None,
            "max_open_positions": MAX_OPEN_POSITIONS,
            "reference_entry_budget_usd": str(LEGACY_BUDGET_USD),
            "execution_enabled": False,
            "paper_execution_blocker": "SIZE_QUOTE_PROVIDER_NOT_CONFIGURED",
            "real_orders_allowed": False,
            "market_timestamp_verified": False,
            "watches": results,
        }
