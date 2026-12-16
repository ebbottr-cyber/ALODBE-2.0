"""Equity REPLAY paper research (BIST, NASDAQ, NYSE, XETRA); never live, never orders.

* Strategy ``equity_sma_20_50`` v1 (the live equity auto-paper rule, long only): the
  signal is computed on a bar's **close** and filled at the **next** bar's open, so no
  bar's own future is ever used (no look-ahead). A signal on the last bar stays pending.
* Sizing follows the central risk rules of the live worker: a stop-out loses at most
  ``RISK_PER_TRADE`` (1 %) of equity, capped by the market's ``RiskLimits``
  (max order / position notional), by cash (spot, no leverage) and the quantity step.
  New entries are blocked while the daily loss or the drawdown limit is breached.
* Exits: protective stop (gap-aware: a gap through the stop fills at the open), take
  profit, trailing stop that only tightens, or the signal turning flat (next open).
  When stop and take are both inside one bar the stop is assumed first (conservative).
* Costs: commission and slippage in basis points per side, reported per trade.
* Data checks: bar order, timezone, OHLC sanity, gaps and suspected unadjusted
  corporate actions (large open/close jumps) are reported with the result.
* Reproducible: pure function of (bars, config); the input hash is in the report.

Results are stored only in ``replay_runs`` / ``replay_trades`` and are labelled
``REPLAY``; they never touch the paper ledger and never count as live performance.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from decimal import ROUND_DOWN, Decimal
from typing import Any

from alodbe.auto.worker import RISK_PER_TRADE
from alodbe.risk.models import RiskLimits

MARKETS = frozenset(("bist", "nasdaq", "nyse", "xetra"))
STRATEGY_ID = "equity_sma_20_50"
STRATEGY_VERSION = "v1"
FAST, SLOW = 20, 50
TIMEFRAMES = ("5m", "1h", "1d")
#: Approximate bars per year for annualising Sharpe / Sortino (regular sessions only).
PERIODS_PER_YEAR = {"1d": 252, "1h": 252 * 7, "5m": 252 * 7 * 12}
#: Gap thresholds: longer than a long weekend plus a holiday is reported as a data gap.
MAX_GAP = {"1d": timedelta(days=5), "1h": timedelta(days=5), "5m": timedelta(days=5)}
CORPORATE_ACTION_JUMP = Decimal("0.40")
MIN_RATIO_BARS = 60
MIN_RATIO_TRADES = 10
MAX_BARS = 20000
ZERO = Decimal(0)


@dataclass(frozen=True)
class ReplayConfig:
    initial_cash: Decimal = Decimal(10000)
    fee_bps: Decimal = Decimal(10)
    slippage_bps: Decimal = Decimal(5)
    stop_pct: Decimal = Decimal("0.06")
    take_pct: Decimal = Decimal("0.12")
    trail_pct: Decimal = Decimal("0.06")
    risk_per_trade: Decimal = RISK_PER_TRADE
    quantity_step: Decimal = Decimal(1)
    timeframe: str = "1d"

    def validate(self) -> None:
        values = (self.initial_cash, self.fee_bps, self.slippage_bps, self.stop_pct)
        values += (self.take_pct, self.trail_pct, self.risk_per_trade, self.quantity_step)
        if not all(isinstance(v, Decimal) and v.is_finite() for v in values):
            raise ValueError("invalid_replay_parameters")
        if self.initial_cash <= 0 or self.quantity_step <= 0:
            raise ValueError("invalid_replay_parameters")
        if not (0 <= self.fee_bps < 1000 and 0 <= self.slippage_bps < 1000):
            raise ValueError("invalid_replay_costs")
        if not (0 < self.stop_pct < 1 and 0 < self.take_pct and 0 < self.trail_pct < 1):
            raise ValueError("invalid_replay_exits")
        # Replay may never take more risk per trade than the live worker.
        if not 0 < self.risk_per_trade <= RISK_PER_TRADE:
            raise ValueError("replay_risk_above_central_limit")
        if self.timeframe not in TIMEFRAMES:
            raise ValueError("unsupported_replay_timeframe")

    def as_json(self) -> dict[str, str]:
        return {k: str(v) for k, v in asdict(self).items()}


@dataclass
class _Bar:
    at: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal


@dataclass
class _Trade:
    seq: int
    entry_at: str
    entry_price: Decimal
    quantity: Decimal
    stop: Decimal
    initial_stop: Decimal
    take: Decimal
    best: Decimal
    commission: Decimal
    slippage: Decimal
    entry_reason: str
    entry_commission: Decimal = ZERO
    exit_at: str | None = None
    exit_price: Decimal | None = None
    exit_reason: str | None = None
    net_pnl: Decimal | None = None
    notes: list[str] = field(default_factory=list)


def _coerce(raw: Any) -> _Bar:
    if isinstance(raw, dict):
        at = raw["time"]
        at = (
            at
            if isinstance(at, datetime)
            else datetime.fromisoformat(str(at).replace("Z", "+00:00"))
        )
        o, h, low, c = (Decimal(str(raw[k])) for k in ("open", "high", "low", "close"))
    else:  # data.base.Candle
        at, o, h, low, c = raw.open_time, raw.open, raw.high, raw.low, raw.close
    if at.utcoffset() is None:
        raise ValueError("replay_bar_time_not_timezone_aware")
    if not all(v.is_finite() and v > 0 for v in (o, h, low, c)):
        raise ValueError("invalid_replay_price")
    if h < max(o, c, low) or low > min(o, c):
        raise ValueError("invalid_replay_ohlc")
    return _Bar(at, o, h, low, c)


def input_sha256(bars: Sequence[_Bar]) -> str:
    canon = "\n".join(
        f"{b.at.isoformat()},{b.open},{b.high},{b.low},{b.close}" for b in bars
    ).encode()
    return hashlib.sha256(canon).hexdigest()


def _floor(qty: Decimal, step: Decimal) -> Decimal:
    return (qty / step).to_integral_value(rounding=ROUND_DOWN) * step


def replay(
    market: str,
    bars: Iterable[Any],
    initial_cash: Any = None,
    fee_bps: Any = None,
    slippage_bps: Any = None,
    *,
    config: ReplayConfig | None = None,
    limits: RiskLimits | None = None,
) -> dict[str, Any]:
    """Run the replay; ``limits`` are the market's central RiskLimits (read only)."""
    if market not in MARKETS:
        raise ValueError("unsupported_replay_market")
    cfg = config or ReplayConfig()
    overrides = {
        k: Decimal(str(v))
        for k, v in (
            ("initial_cash", initial_cash),
            ("fee_bps", fee_bps),
            ("slippage_bps", slippage_bps),
        )
        if v is not None
    }
    if overrides:
        cfg = ReplayConfig(**{**asdict(cfg), **overrides})
    cfg.validate()
    limits = limits or RiskLimits()
    series = [_coerce(b) for b in bars]
    if len(series) > MAX_BARS:
        raise ValueError("too_many_replay_bars")
    for prev, cur in zip(series, series[1:], strict=False):
        if cur.at <= prev.at:
            raise ValueError("invalid_replay_bar_order")

    fee = cfg.fee_bps / 10000
    slip = cfg.slippage_bps / 10000
    cash = cfg.initial_cash
    trades: list[_Trade] = []
    position: _Trade | None = None
    pending: str | None = None
    closes: list[Decimal] = []
    curve: list[tuple[str, Decimal]] = []
    peak = cfg.initial_cash
    max_dd = ZERO
    gaps: list[dict[str, str]] = []
    actions: list[dict[str, str]] = []
    blocked: dict[str, int] = {}
    exposure_bars = 0
    day_key = None
    day_start = cfg.initial_cash

    def equity_at(price: Decimal) -> Decimal:
        return cash + (position.quantity * price if position else ZERO)

    def close_position(bar: _Bar, raw_price: Decimal, reason: str) -> None:
        nonlocal cash, position
        assert position is not None
        price = raw_price * (1 - slip)
        proceeds = position.quantity * price
        commission = proceeds * fee
        cash += proceeds - commission
        position.exit_at = bar.at.isoformat()
        position.exit_price = price
        position.exit_reason = reason
        position.commission += commission
        position.slippage += position.quantity * raw_price * slip
        position.net_pnl = (
            proceeds
            - commission
            - position.quantity * position.entry_price
            - position.entry_commission
        )
        position = None

    for i, bar in enumerate(series):
        prev = series[i - 1] if i else None
        if prev is not None:
            if bar.at - prev.at > MAX_GAP[cfg.timeframe]:
                gaps.append({"from": prev.at.isoformat(), "to": bar.at.isoformat()})
            # open-to-close gap or close-to-close move: either can hide an unadjusted split
            jump = max(abs(bar.open / prev.close - 1), abs(bar.close / prev.close - 1))
            if jump > CORPORATE_ACTION_JUMP:
                actions.append(
                    {"at": bar.at.isoformat(), "jump": str(jump.quantize(Decimal("0.0001")))}
                )
                if position is not None:
                    position.notes.append("suspected_corporate_action_while_open")
        key = bar.at.date()
        if key != day_key:
            day_key = key
            day_start = equity_at(prev.close) if prev else cash

        # 1) orders decided at the previous close execute at this bar's open
        if pending == "exit" and position is not None:
            close_position(bar, bar.open, "SIGNAL_FLAT")
        elif pending == "entry" and position is None:
            equity = cash
            drawdown_pct = (peak - equity) / peak * 100 if peak > 0 else ZERO
            reason = None
            if not limits.trading_enabled:
                reason = "trading_disabled"
            elif drawdown_pct >= limits.max_drawdown_pct:
                reason = "max_drawdown"
            elif day_start - equity >= limits.max_daily_loss:
                reason = "daily_loss_limit"
            if reason:
                blocked[reason] = blocked.get(reason, 0) + 1
            else:
                price = bar.open * (1 + slip)
                notional = equity * cfg.risk_per_trade / cfg.stop_pct
                notional = min(
                    notional,
                    limits.max_order_notional,
                    limits.max_position_notional,
                    limits.max_market_exposure,
                    cash / (1 + fee),
                )
                qty = _floor(notional / (price * (1 + fee)), cfg.quantity_step)
                if qty > 0:
                    commission = qty * price * fee
                    cash -= qty * price + commission
                    stop = price * (1 - cfg.stop_pct)
                    position = _Trade(
                        seq=len(trades) + 1,
                        entry_at=bar.at.isoformat(),
                        entry_price=price,
                        quantity=qty,
                        stop=stop,
                        initial_stop=stop,
                        take=price * (1 + cfg.take_pct),
                        best=price,
                        commission=commission,
                        entry_commission=commission,
                        slippage=qty * bar.open * slip,
                        entry_reason=f"sma{FAST}>sma{SLOW}@prev_close",
                    )
                    trades.append(position)
                else:
                    blocked["size_below_quantity_step"] = (
                        blocked.get("size_below_quantity_step", 0) + 1
                    )
        pending = None

        # 2) protective exits inside this bar, using levels known before the bar
        if position is not None:
            if bar.low <= position.stop:
                reason = "TRAILING_STOP" if position.stop > position.initial_stop else "STOP_LOSS"
                close_position(bar, min(bar.open, position.stop), reason)
            elif bar.high >= position.take:
                close_position(bar, max(bar.open, position.take), "TAKE_PROFIT")
            else:
                position.best = max(position.best, bar.high)
                position.stop = max(position.stop, position.best * (1 - cfg.trail_pct))

        # 3) mark to the close, then decide on the close (executed next bar)
        if position is not None:
            exposure_bars += 1
        equity = equity_at(bar.close)
        curve.append((bar.at.isoformat(), equity))
        peak = max(peak, equity)
        if peak > 0:
            max_dd = max(max_dd, (peak - equity) / peak * 100)
        closes.append(bar.close)
        if len(closes) > SLOW:
            closes.pop(0)
        if len(closes) == SLOW:
            fast = sum(closes[-FAST:]) / FAST
            slow = sum(closes) / SLOW
            if fast > slow and position is None:
                pending = "entry"
            elif fast <= slow and position is not None:
                pending = "exit"

    last_close = series[-1].close if series else None
    final_equity = equity_at(last_close) if last_close is not None else cash
    closed = [t for t in trades if t.exit_at is not None]
    return {
        "mode": "REPLAY",
        "counts_as_live_performance": False,
        "real_orders_allowed": False,
        "market": market,
        "strategy_id": STRATEGY_ID,
        "strategy_version": STRATEGY_VERSION,
        "config": cfg.as_json(),
        "risk_limits": {
            "max_order_notional": str(limits.max_order_notional),
            "max_position_notional": str(limits.max_position_notional),
            "max_daily_loss": str(limits.max_daily_loss),
            "max_drawdown_pct": str(limits.max_drawdown_pct),
        },
        "bars": len(series),
        "first_bar": series[0].at.isoformat() if series else None,
        "last_bar": series[-1].at.isoformat() if series else None,
        "input_sha256": input_sha256(series),
        "trades": [_trade_json(t) for t in trades],
        "open_positions": [_trade_json(t) for t in trades if t.exit_at is None],
        "pending_signal_at_end": pending,
        "entries_blocked": blocked,
        "cash": str(cash),
        "final_equity": str(final_equity),
        "net_pnl": str(final_equity - cfg.initial_cash),
        "metrics": _metrics(closed, curve, cfg, max_dd, exposure_bars, len(series)),
        "data_quality": {
            "status": "WARN" if gaps or actions else "OK",
            "gaps": gaps[:50],
            "gap_count": len(gaps),
            "suspected_corporate_actions": actions[:50],
            "corporate_action_count": len(actions),
        },
        "equity_curve": [(t, str(v)) for t, v in curve[-500:]],
    }


def _trade_json(t: _Trade) -> dict[str, Any]:
    return {
        "seq": t.seq,
        "direction": "long",
        "entry_at": t.entry_at,
        "entry_price": str(t.entry_price),
        "quantity": str(t.quantity),
        "stop": str(t.stop),
        "take": str(t.take),
        "exit_at": t.exit_at,
        "exit_price": str(t.exit_price) if t.exit_price is not None else None,
        "exit_reason": t.exit_reason,
        "commission": str(t.commission),
        "slippage": str(t.slippage),
        "net_pnl": str(t.net_pnl) if t.net_pnl is not None else None,
        "entry_reason": t.entry_reason,
        "notes": t.notes,
        "status": "closed" if t.exit_at else "open",
    }


def _metrics(closed, curve, cfg, max_dd, exposure_bars, bars) -> dict[str, Any]:
    wins = [t.net_pnl for t in closed if t.net_pnl > 0]
    losses = [t.net_pnl for t in closed if t.net_pnl <= 0]
    gross_win = sum(wins, ZERO)
    gross_loss = -sum(losses, ZERO)
    q = Decimal("0.0001")
    out: dict[str, Any] = {
        "closed_trades": len(closed),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": str((Decimal(len(wins)) / len(closed)).quantize(q)) if closed else None,
        "profit_factor": str((gross_win / gross_loss).quantize(q)) if gross_loss > 0 else None,
        "max_drawdown_pct": str(max_dd.quantize(q)),
        "exposure_pct": str((Decimal(exposure_bars) / bars * 100).quantize(q)) if bars else None,
        "total_return_pct": (
            str(((curve[-1][1] / cfg.initial_cash - 1) * 100).quantize(q)) if curve else None
        ),
        "commission_total": str(sum((t.commission for t in closed), ZERO)),
        "slippage_total": str(sum((t.slippage for t in closed), ZERO)),
    }
    if gross_loss == 0 and closed:
        out["profit_factor_note"] = "no_losing_trades"
    returns = [b / a - 1 for (_, a), (_, b) in zip(curve, curve[1:], strict=False) if a > 0]
    if len(returns) < MIN_RATIO_BARS or len(closed) < MIN_RATIO_TRADES:
        out.update(sharpe=None, sortino=None, ratio_note="insufficient_sample")
        return out
    n = Decimal(len(returns))
    mean = sum(returns, ZERO) / n
    var = sum(((r - mean) ** 2 for r in returns), ZERO) / (n - 1)
    downside = sum((min(r, ZERO) ** 2 for r in returns), ZERO) / n
    ann = Decimal(PERIODS_PER_YEAR[cfg.timeframe]).sqrt()
    out["sharpe"] = str((mean / var.sqrt() * ann).quantize(q)) if var > 0 else None
    out["sortino"] = str((mean / downside.sqrt() * ann).quantize(q)) if downside > 0 else None
    return out


def config_hash(cfg: ReplayConfig) -> str:
    return hashlib.sha256(json.dumps(cfg.as_json(), sort_keys=True).encode()).hexdigest()
