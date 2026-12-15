"""Causal SMA20/50 equity research baseline, isolated from the paper ledger.

Daily observations only. A replay uses the next eligible observed bar's open,
not the close that generated the signal. Neither a replay nor its latest bias
is a live order or authorization to trade.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from alodbe.data.base import Candle, DataSourceError, Timeframe
from alodbe.data.quality import assess_candles
from alodbe.markets.base import AssetClass, MarketEngine

STRATEGY_ID = "EQUITY_SMA20_50_BASELINE_V1"
FAST = 20
SLOW = 50
MAX_BARS = 5000
BPS = Decimal(10000)
DAY = timedelta(days=1)


@dataclass(frozen=True, slots=True)
class ReplayConfig:
    initial_cash: Decimal
    entry_budget: Decimal
    fee_bps: Decimal
    slippage_bps: Decimal

    def __post_init__(self) -> None:
        values = (self.initial_cash, self.entry_budget, self.fee_bps, self.slippage_bps)
        if not all(v.is_finite() for v in values):
            raise ValueError("nonfinite_replay_parameters")
        if not 0 < self.entry_budget <= self.initial_cash <= Decimal("1000000000"):
            raise ValueError("invalid_research_capital_or_budget")
        if not 0 <= self.fee_bps <= 1000 or not 0 <= self.slippage_bps <= 1000:
            raise ValueError("invalid_research_cost_bps")


def _bias(fast: Decimal, slow: Decimal) -> str:
    return "LONG_BIAS" if fast > slow else "FLAT_BIAS"


def _digest(bars: Sequence[Candle], market_id: str, adapter_id: str) -> str:
    digest = hashlib.sha256()
    digest.update(json.dumps([market_id, adapter_id, Timeframe.D1.value]).encode())
    for bar in bars:
        fields = (
            bar.symbol,
            bar.open_time.astimezone(UTC).isoformat(),
            str(bar.open),
            str(bar.high),
            str(bar.low),
            str(bar.close),
            str(bar.volume),
        )
        digest.update(json.dumps(fields, separators=(",", ":")).encode())
        digest.update(b"\n")
    return digest.hexdigest()


def research(
    engine: MarketEngine,
    adapter_id: str,
    symbol: str,
    bars: Sequence[Candle],
    now: datetime,
    config: ReplayConfig,
    *,
    trade_plan: list[dict] | None = None,
) -> dict:
    if engine.spec.asset_class is not AssetClass.EQUITY:
        raise DataSourceError("equity_market_required")
    if len(bars) > MAX_BARS:
        raise DataSourceError("equity_research_bar_limit")
    quality = assess_candles(bars, symbol, Timeframe.D1, now, engine)
    base = {
        "strategy": STRATEGY_ID,
        "market_id": engine.id,
        "currency": engine.spec.quote_currency,
        "adapter_id": adapter_id,
        "instrument_id": symbol,
        "timeframe": "1d",
        "mode": "historical_research_only",
        "execution_enabled": False,
        "real_orders_allowed": False,
        "quality": asdict(quality),
        "parameters": {k: str(v) for k, v in asdict(config).items()},
        "coverage_verified": False,
        "corporate_actions_verified": False,
        "holiday_calendar_verified": False,
        "liquidity_model_verified": False,
        "latest_bias": "HOLD",
        "metrics": None,
        "recent_simulated_trades": [],
    }
    if not quality.structurally_valid:
        return {**base, "status": "BLOCKED", "reason": "DATASET_QUALITY_REJECTED"}
    if len(bars) < SLOW + 1:
        return {**base, "status": "BLOCKED", "reason": "INSUFFICIENT_CLOSED_DAILY_BARS"}

    cash = config.initial_cash
    quantity = Decimal(0)
    fast_sum = slow_sum = Decimal(0)
    peak = cash
    max_drawdown = Decimal(0)
    fees = Decimal(0)
    completed = 0
    entries = 0
    trades = []
    recent_bias = "HOLD"
    previous_signal_at: datetime | None = None
    latest_fast = latest_slow = Decimal(0)
    fee_rate = config.fee_bps / BPS
    slip = config.slippage_bps / BPS

    for i, bar in enumerate(bars):
        stamp = bar.open_time.astimezone(UTC)
        # Execute a previous signal only after its conservative close time.
        # An adjacent daily timestamp less than 24h later is not eligible.
        # No hindsight gate using this bar's completed volume; liquidity is unmodeled.
        if previous_signal_at is not None and stamp >= previous_signal_at + DAY:
            if recent_bias == "LONG_BIAS" and quantity == 0:
                price = bar.open * (1 + slip)
                unit_cost = price * (1 + fee_rate)
                qty = min(cash, config.entry_budget) // unit_cost
                if qty > 0:
                    fee = qty * price * fee_rate
                    cash -= qty * price + fee
                    fees += fee
                    quantity = qty
                    entries += 1
                    trades.append(
                        {
                            "side": "buy",
                            "signal_bar_open_utc": previous_signal_at.isoformat(),
                            "simulated_open_utc": stamp.isoformat(),
                            "quantity": str(qty),
                            "simulated_price": str(price),
                            "fee": str(fee),
                        }
                    )
            elif recent_bias == "FLAT_BIAS" and quantity > 0:
                price = bar.open * (1 - slip)
                fee = quantity * price * fee_rate
                cash += quantity * price - fee
                fees += fee
                completed += 1
                trades.append(
                    {
                        "side": "sell",
                        "signal_bar_open_utc": previous_signal_at.isoformat(),
                        "simulated_open_utc": stamp.isoformat(),
                        "quantity": str(quantity),
                        "simulated_price": str(price),
                        "fee": str(fee),
                    }
                )
                quantity = Decimal(0)

        # Mark only from this bar's close; this mark is never an execution price.
        equity = cash + quantity * bar.close
        peak = max(peak, equity)
        max_drawdown = max(max_drawdown, (peak - equity) / peak)
        fast_sum += bar.close
        slow_sum += bar.close
        if i >= FAST:
            fast_sum -= bars[i - FAST].close
        if i >= SLOW:
            slow_sum -= bars[i - SLOW].close
        if i >= SLOW - 1:
            latest_fast = fast_sum / FAST
            latest_slow = slow_sum / SLOW
            recent_bias = _bias(latest_fast, latest_slow)
            previous_signal_at = stamp

    equity = cash + quantity * bars[-1].close
    if trade_plan is not None:
        trade_plan.extend(trades)
    return {
        **base,
        "status": "RESEARCH_COMPLETE",
        "reason": "HISTORICAL_SIMULATION_NOT_EXECUTION",
        "dataset_sha256": _digest(bars, engine.id, adapter_id),
        "latest_bias": recent_bias,
        "latest_signal_bar_open_utc": previous_signal_at.isoformat()
        if previous_signal_at is not None
        else None,
        "sma20": str(latest_fast),
        "sma50": str(latest_slow),
        "metrics": {
            "initial_cash": str(config.initial_cash),
            "ending_cash": str(cash),
            "ending_equity_close_mark": str(equity),
            "net_pnl_close_mark": str(equity - config.initial_cash),
            "return_pct": str((equity / config.initial_cash - 1) * 100),
            "max_drawdown_pct_close_marks": str(max_drawdown * 100),
            "fees_paid": str(fees),
            "entry_count": entries,
            "completed_round_trips": completed,
            "open_quantity": str(quantity),
            "simulated_trade_count": len(trades),
        },
        "recent_simulated_trades": trades[-50:],
    }
