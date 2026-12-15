"""Contract for connecting the EXISTING virtual AI office (no new office is created here).

The existing AI office will later act as the top-level coordination and decision-support
layer. ALODBE exposes a narrow, read-mostly boundary to it:

* the office may READ system health, market states, risk limits and paper ledger state;
* the office may PROPOSE decisions (e.g. "reduce exposure on bist"), which ALODBE records
  and which must still pass the central risk manager and paper-only routing;
* the office can never route live orders, change the trading mode or bypass risk checks.

The initial transport observes the existing office's local health endpoint only.
Agent identities and decision exchange remain unverified.
"""

from __future__ import annotations

import http.client
import json
import re
import ssl
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol

from alodbe.core.clock import Clock, utc_iso


class OfficeConnectionState(StrEnum):
    NOT_CONNECTED = "not_connected"
    CONNECTED = "connected"
    HEALTH_REACHABLE = "health_reachable"
    HEALTH_DEGRADED = "health_degraded"


@dataclass(frozen=True, slots=True)
class DecisionProposal:
    source: str  # which office agent proposed it
    market_id: str
    kind: str  # e.g. "risk_adjustment", "model_review", "pause_market"
    rationale: str
    payload: dict[str, Any] = field(default_factory=dict)


class DecisionSupportBridge(Protocol):
    def state(self) -> OfficeConnectionState: ...

    def status(self, *, refresh: bool = False, wait: bool = True) -> dict[str, Any]: ...

    def publish_snapshot(self, snapshot: dict[str, Any]) -> None: ...

    def receive_proposals(self) -> list[DecisionProposal]: ...


class UnconnectedOfficeBridge:
    """Default bridge: nothing is connected, nothing is sent, no proposals exist."""

    def state(self) -> OfficeConnectionState:
        return OfficeConnectionState.NOT_CONNECTED

    def status(self, *, refresh: bool = False, wait: bool = True) -> dict[str, Any]:
        return _report("NOT_CONFIGURED", configured=False)

    def publish_snapshot(self, snapshot: dict[str, Any]) -> None:
        return None

    def receive_proposals(self) -> list[DecisionProposal]:
        return []


PROBE_INTERVAL_SECONDS = 15
PROBE_MAX_AGE_SECONDS = 30
MAX_HEALTH_BYTES = 16 * 1024
_SAFE_VALUE = re.compile(r"[A-Za-z0-9_.-]{1,64}")


def _report(reason: str, *, configured: bool, checked_at: str | None = None) -> dict[str, Any]:
    return {
        "state": OfficeConnectionState.NOT_CONNECTED.value,
        "reason": reason,
        "configured": configured,
        "checked_at": checked_at,
        "health": None,
        "agent_status_verified": False,
        "decision_exchange_enabled": False,
        "execution_authorized": False,
        "real_orders_allowed": False,
    }


def fetch_local_health(port: int, ca_file: Path) -> dict[str, Any]:
    """Fixed loopback HTTPS GET only; never send office or ALODBE credentials."""
    context = ssl.create_default_context(cafile=str(ca_file))
    connection = http.client.HTTPSConnection("127.0.0.1", port, context=context, timeout=3)
    try:
        connection.request(
            "GET", "/api/health", headers={"Accept": "application/json", "Connection": "close"}
        )
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError("office_health_http_status")
        if response.headers.get_content_type() != "application/json":
            raise ValueError("office_health_content_type")
        data = response.read(MAX_HEALTH_BYTES + 1)
        if len(data) > MAX_HEALTH_BYTES:
            raise ValueError("office_health_response_limit")
        return json.loads(data)
    finally:
        connection.close()


class LocalOfficeHealthBridge(UnconnectedOfficeBridge):
    """Opt-in health monitor; no new office, LLM, agent tasks, or write requests."""

    def __init__(
        self,
        port: int,
        ca_file: Path,
        clock: Clock,
        fetch: Callable[[int, Path], dict[str, Any]] = fetch_local_health,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if not 1 <= port <= 65535:
            raise ValueError("invalid_office_health_port")
        self._port = port
        self._ca_file = ca_file
        self._clock = clock
        self._fetch = fetch
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._last: float | None = None
        self._cached = _report("NOT_PROBED", configured=True)
        self._probing = False

    def state(self) -> OfficeConnectionState:
        return OfficeConnectionState(self.status()["state"])

    def status(self, *, refresh: bool = False, wait: bool = True) -> dict[str, Any]:
        """``wait=False`` (dashboard): a due probe runs in the background and the
        cached report is returned at once, so a slow office never delays the panel."""
        if refresh and not wait:
            self._refresh_in_background()
            refresh = False
        with self._lock:
            now = self._monotonic()
            if refresh and (self._last is None or now - self._last >= PROBE_INTERVAL_SECONDS):
                self._cached = self._probe()
                self._last = self._monotonic()
            if self._last is not None and self._monotonic() - self._last > PROBE_MAX_AGE_SECONDS:
                return _report(
                    "PROBE_STALE", configured=True, checked_at=self._cached["checked_at"]
                )
            return {
                **self._cached,
                "health": dict(self._cached["health"]) if self._cached["health"] else None,
            }

    def _refresh_in_background(self) -> None:
        with self._lock:
            due = self._last is None or self._monotonic() - self._last >= PROBE_INTERVAL_SECONDS
            if not due or self._probing:
                return
            self._probing = True

        def run() -> None:
            try:
                report = self._probe()
                with self._lock:
                    self._cached = report
                    self._last = self._monotonic()
            finally:
                with self._lock:
                    self._probing = False

        threading.Thread(target=run, name="office-health-probe", daemon=True).start()

    def _probe(self) -> dict[str, Any]:
        base = _report("HEALTH_UNAVAILABLE", configured=True, checked_at=utc_iso(self._clock.now()))
        try:
            raw = self._fetch(self._port, self._ca_file)
            if not isinstance(raw, dict) or type(raw.get("ok")) is not bool:
                raise ValueError("office_health_schema_mismatch")
            fields = ("version", "db", "llm")
            if any(
                not isinstance(raw.get(k), str) or not _SAFE_VALUE.fullmatch(raw[k]) for k in fields
            ):
                raise ValueError("office_health_schema_mismatch")
        except (ValueError, OSError, http.client.HTTPException, UnicodeError):
            return base
        health = {k: raw[k] for k in ("ok", *fields)}
        healthy = health["ok"] and health["db"].lower() == "wal" and health["llm"] == "AI_CONNECTED"
        return {
            **base,
            "state": (
                OfficeConnectionState.HEALTH_REACHABLE.value
                if healthy
                else OfficeConnectionState.HEALTH_DEGRADED.value
            ),
            "reason": "HEALTH_SCHEMA_MATCHED_AGENT_CONTRACT_UNVERIFIED",
            "health": health,
        }
