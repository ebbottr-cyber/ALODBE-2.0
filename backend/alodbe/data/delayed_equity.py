"""Operator-authorized delayed trade observations, distinct from quotes and replay."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

from alodbe.data.base import DataSourceError
from alodbe.data.equity_updates import EQUITY_MARKETS
from alodbe.markets.base import MarketEngine
from alodbe.markets.calendars import session_window

MODE = "DELAYED_AUTO_PAPER"
LIVE_MODE = "LIVE_QUOTE_PAPER"
BAR = timedelta(minutes=5)
MAX_MARKET_DELAY = timedelta(minutes=20)
MAX_DELIVERY_DELAY = timedelta(minutes=3)
MAX_PROCESS_DELAY = timedelta(minutes=3)
MAX_FEED_BYTES = 512 * 1024
MAX_OBSERVATIONS = 512
SLIPPAGE_BPS = Decimal(10)
MAX_VOLUME_SHARE = Decimal("0.01")


def _stamp(value: str) -> datetime:
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError("delayed_feed_requires_timezone")
    return stamp.astimezone(UTC)


def next_bar_open(at: datetime) -> datetime:
    """First complete 5-minute interval on or after the decision."""
    floor = at.replace(minute=at.minute // 5 * 5, second=0, microsecond=0)
    return floor if at == floor else floor + BAR


@dataclass(frozen=True, slots=True)
class DelayedObservation:
    market_id: str
    symbol: str
    source_id: str
    permission_ref: str
    opened_at: datetime
    closed_at: datetime
    observed_at: datetime
    available_at: datetime
    received_at: datetime
    close_price: Decimal
    volume: Decimal
    corporate_action_clear: bool

    def validate(self, engine: MarketEngine, symbol: str, now: datetime) -> None:
        if (
            self.market_id not in EQUITY_MARKETS
            or self.market_id != engine.id
            or self.symbol != symbol
            or not self.source_id.strip()
            or len(self.source_id) > 100
            or not self.permission_ref.strip()
            or len(self.permission_ref) > 200
        ):
            raise DataSourceError("delayed_observation_identity_mismatch")
        stamps = (
            self.opened_at,
            self.closed_at,
            self.observed_at,
            self.available_at,
            self.received_at,
        )
        if any(stamp.utcoffset() is None for stamp in (*stamps, now)):
            raise DataSourceError("delayed_observation_timezone_required")
        if not (
            self.opened_at
            <= self.observed_at
            < self.closed_at
            <= self.available_at
            <= self.received_at
            <= now
        ):
            raise DataSourceError("delayed_observation_invalid_timeline")
        if (
            self.available_at - self.closed_at > MAX_MARKET_DELAY
            or self.received_at - self.available_at > MAX_DELIVERY_DELAY
            or now - self.received_at > MAX_PROCESS_DELAY
            or now - self.closed_at > MAX_MARKET_DELAY + MAX_DELIVERY_DELAY + MAX_PROCESS_DELAY
        ):
            raise DataSourceError("delayed_observation_stale")
        session = engine.spec.session
        tz = ZoneInfo(engine.spec.timezone)
        window = session_window(
            engine.id, tz, self.opened_at.astimezone(tz).date(), session.open, session.close
        )
        if (
            window is None
            or not engine.is_session_open(self.opened_at)
            or (self.opened_at - window[0]) % BAR
            or self.closed_at != min(self.opened_at + BAR, window[1])
        ):
            raise DataSourceError("delayed_observation_invalid_session")
        if not self.corporate_action_clear:
            raise DataSourceError("delayed_observation_corporate_action_review")
        if not all(value.is_finite() and value > 0 for value in (self.close_price, self.volume)):
            raise DataSourceError("delayed_observation_invalid_price_or_volume")

    @property
    def max_quantity(self) -> Decimal:
        return self.volume * MAX_VOLUME_SHARE

    def simulated_price(self, side: str) -> Decimal:
        cost = SLIPPAGE_BPS / 10_000
        return self.close_price * (1 + cost if side == "buy" else 1 - cost)


class DelayedEquityFeed:
    """Read bounded snapshots from a permitted local publisher."""

    def __init__(self, path: Path, market_id: str, source_id: str, permission_ref: str) -> None:
        self.path = path
        self.market_id = market_id
        self.source_id = source_id
        self.permission_ref = permission_ref

    def observations(self) -> dict[str, tuple[DelayedObservation, ...]]:
        try:
            with self.path.open("rb") as stream:
                raw = stream.read(MAX_FEED_BYTES + 1)
            if len(raw) > MAX_FEED_BYTES:
                raise DataSourceError("delayed_feed_too_large")
            payload = json.loads(raw, parse_float=Decimal)
            if (
                payload["schema"] != "alodbe.delayed_equity.v1"
                or payload["market_id"] != self.market_id
                or payload["source_id"] != self.source_id
                or payload["permission_ref"] != self.permission_ref
                or payload["timeframe"] != "5m"
                or payload["price_basis"] != "raw"
            ):
                raise DataSourceError("delayed_feed_identity_or_permission_mismatch")
            rows = payload["observations"]
            if not isinstance(rows, list) or len(rows) > MAX_OBSERVATIONS:
                raise DataSourceError("delayed_feed_invalid_length")
            grouped: dict[str, list[DelayedObservation]] = {}
            seen = set()
            for row in rows:
                symbol = row["symbol"]
                if not isinstance(symbol, str) or not 1 <= len(symbol) <= 20:
                    raise ValueError("invalid_symbol")
                obs = DelayedObservation(
                    self.market_id,
                    symbol,
                    self.source_id,
                    self.permission_ref,
                    _stamp(row["opened_at"]),
                    _stamp(row["closed_at"]),
                    _stamp(row["observed_at"]),
                    _stamp(row["available_at"]),
                    _stamp(row["received_at"]),
                    Decimal(row["close_price"]),
                    Decimal(row["volume"]),
                    row["corporate_action_clear"] is True,
                )
                key = (symbol, obs.opened_at)
                if key in seen:
                    raise DataSourceError("delayed_feed_duplicate_bar")
                seen.add(key)
                grouped.setdefault(symbol, []).append(obs)
            return {
                symbol: tuple(sorted(items, key=lambda obs: obs.opened_at))
                for symbol, items in grouped.items()
            }
        except FileNotFoundError:
            raise DataSourceError("delayed_feed_missing") from None
        except (OSError, KeyError, ValueError, TypeError, InvalidOperation) as exc:
            raise DataSourceError("delayed_feed_invalid") from exc

    def check(self) -> str | None:
        try:
            if not self.observations():
                return "delayed_feed_empty"
        except DataSourceError as exc:
            return str(exc)
        return None
