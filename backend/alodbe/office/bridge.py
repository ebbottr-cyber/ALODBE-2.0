"""Contract for connecting the EXISTING virtual AI office (no new office is created here).

The existing AI office will later act as the top-level coordination and decision-support
layer. ALODBE exposes a narrow, read-mostly boundary to it:

* the office may READ system health, market states, risk limits and paper ledger state;
* the office may PROPOSE decisions (e.g. "reduce exposure on bist"), which ALODBE records
  and which must still pass the central risk manager and paper-only routing;
* the office can never route live orders, change the trading mode or bypass risk checks.

In FOUNDATION V2.0.001 no transport is implemented; the bridge reports ``not_connected``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol


class OfficeConnectionState(StrEnum):
    NOT_CONNECTED = "not_connected"
    CONNECTED = "connected"


@dataclass(frozen=True, slots=True)
class DecisionProposal:
    source: str  # which office agent proposed it
    market_id: str
    kind: str  # e.g. "risk_adjustment", "model_review", "pause_market"
    rationale: str
    payload: dict[str, Any] = field(default_factory=dict)


class DecisionSupportBridge(Protocol):
    def state(self) -> OfficeConnectionState: ...

    def publish_snapshot(self, snapshot: dict[str, Any]) -> None: ...

    def receive_proposals(self) -> list[DecisionProposal]: ...


class UnconnectedOfficeBridge:
    """Default bridge: nothing is connected, nothing is sent, no proposals exist."""

    def state(self) -> OfficeConnectionState:
        return OfficeConnectionState.NOT_CONNECTED

    def publish_snapshot(self, snapshot: dict[str, Any]) -> None:
        return None

    def receive_proposals(self) -> list[DecisionProposal]:
        return []
