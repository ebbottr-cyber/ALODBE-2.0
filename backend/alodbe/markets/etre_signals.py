"""ETRE -> ALODBE signal intake contract (``alodbe.etre_signal.v1``), read-only.

ETRE_LEVERAGED_TREND is not rewritten here and its source is not in this repository.
ALODBE executes ETRE *signals* in its own independent paper ledger under central
risk. Until the existing ETRE worker publishes this file, Binance auto paper stays
BLOCKED with ``etre_signal_contract_not_published``; that is the missing contract.

File (written atomically by ETRE, path ``ALODBE_ETRE_SIGNAL_FILE``)::

    {"schema": "alodbe.etre_signal.v1", "strategy": "ETRE_LEVERAGED_TREND",
     "upstream_commit": "<40-hex commit>", "worker_id": "etre-vps-1",
     "generated_at": "2026-12-15T15:00:00Z",
     "signals": [{"symbol": "BTCUSDT", "direction": "long|short|flat",
                  "signal_at": "...", "leverage": "3", "stop_loss_pct": "0.02",
                  "take_profit_pct": "0.04", "regime": "trend_up", "reason": "..."}]}

No order, key or process control of ETRE is involved.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

from alodbe.auto.signals import Signal
from alodbe.core.clock import Clock
from alodbe.markets.etre_bridge import STRATEGY, UPSTREAM_COMMIT

SCHEMA = "alodbe.etre_signal.v1"
MAX_FILE_BYTES = 256 * 1024
MAX_SIGNAL_FILE_AGE = timedelta(seconds=90)
MAX_SYMBOLS = 10
_SYMBOL = re.compile(r"[A-Z0-9]{2,20}USDT")
_WORKER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")


def _read(path: Path) -> bytes:
    from alodbe.markets.etre_bridge import _read_status_bytes

    return _read_status_bytes(path)


def _ts(value: object) -> datetime:
    if not isinstance(value, str):
        raise ValueError("timestamp")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.utcoffset() is None:
        raise ValueError("timestamp_tz")
    return parsed


class EtreSignalFile:
    strategy_id = STRATEGY

    def __init__(
        self,
        path: Path | None,
        clock: Clock,
        read: Callable[[Path], bytes] = _read,
        expected_commit: str = UPSTREAM_COMMIT,
    ) -> None:
        self._path = path
        self._clock = clock
        self._read = read
        self._commit = expected_commit
        self.worker_id: str | None = None

    def _load(self) -> tuple[dict | None, str | None]:
        if self._path is None:
            return None, "etre_signal_contract_not_published"
        try:
            raw = self._read(self._path)
        except FileNotFoundError:
            return None, "etre_signal_contract_not_published"
        except OSError:
            return None, "etre_signal_file_unreadable"
        if len(raw) > MAX_FILE_BYTES:
            return None, "etre_signal_file_too_large"
        try:
            payload = json.loads(raw)
        except ValueError:
            return None, "etre_signal_file_invalid_json"
        if not isinstance(payload, dict) or payload.get("schema") != SCHEMA:
            return None, "etre_signal_schema_mismatch"
        if payload.get("strategy") != STRATEGY:
            return None, "etre_strategy_identity_mismatch"
        if payload.get("upstream_commit") != self._commit:
            return None, "etre_commit_not_verified"
        worker = payload.get("worker_id")
        if not isinstance(worker, str) or not _WORKER.fullmatch(worker):
            return None, "etre_worker_identity_missing"
        try:
            generated = _ts(payload.get("generated_at"))
        except ValueError:
            return None, "etre_signal_timestamp_invalid"
        age = self._clock.now() - generated
        if age < timedelta(seconds=-2) or age > MAX_SIGNAL_FILE_AGE:
            return None, "etre_signal_file_stale_or_future"
        signals = payload.get("signals")
        if not isinstance(signals, list) or len(signals) > MAX_SYMBOLS:
            return None, "etre_signal_list_invalid"
        self.worker_id = worker
        return payload, None

    def preflight(self) -> str | None:
        return self._load()[1]

    def universe(self) -> tuple[str, ...]:
        payload, _ = self._load()
        if payload is None:
            return ()
        symbols = []
        for row in payload["signals"]:
            if isinstance(row, dict) and isinstance(row.get("symbol"), str):
                if _SYMBOL.fullmatch(row["symbol"]) and row["symbol"] not in symbols:
                    symbols.append(row["symbol"])
        return tuple(symbols)

    def signal(self, symbol: str, now: datetime) -> Signal:
        payload, blocker = self._load()
        if payload is None:
            return Signal(symbol, "hold", blocker or "etre_signal_unavailable", None, stale=True)
        rows = [r for r in payload["signals"] if isinstance(r, dict) and r.get("symbol") == symbol]
        if len(rows) != 1:
            return Signal(symbol, "hold", "etre_signal_missing_for_symbol", None)
        row = rows[0]
        try:
            direction = row["direction"]
            if direction not in ("long", "short", "flat"):
                raise ValueError("direction")
            signal_at = _ts(row["signal_at"])
            leverage = Decimal(str(row.get("leverage", "1")))
            stop = Decimal(str(row["stop_loss_pct"]))
            take = Decimal(str(row["take_profit_pct"]))
        except (KeyError, ValueError, InvalidOperation):
            return Signal(symbol, "hold", "etre_signal_invalid", None)
        if signal_at > now or now - signal_at > MAX_SIGNAL_FILE_AGE * 10:
            return Signal(symbol, "hold", "etre_signal_stale_or_future", None, stale=True)
        if not (Decimal(1) <= leverage <= Decimal(5)):
            return Signal(symbol, "hold", "etre_leverage_out_of_bounds", None)
        if not (Decimal(0) < stop <= Decimal("0.2")) or not (Decimal(0) < take <= Decimal(1)):
            return Signal(symbol, "hold", "etre_stop_or_take_invalid", None)
        regime = row.get("regime") if isinstance(row.get("regime"), str) else None
        reason = str(row.get("reason") or f"ETRE_{direction.upper()}")[:80]
        return Signal(
            symbol,
            direction,
            reason,
            signal_at,
            regime=regime,
            stop_pct=stop,
            take_pct=take,
            leverage=leverage,
        )


__all__ = ["SCHEMA", "EtreSignalFile"]
