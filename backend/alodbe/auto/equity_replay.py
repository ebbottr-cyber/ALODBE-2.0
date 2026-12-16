"""Offline research only; no live ledger, orders, or model promotion."""
from decimal import Decimal
from datetime import datetime

MARKETS = frozenset(("bist", "nasdaq", "nyse", "xetra"))

def replay(market, bars, initial_cash, fee_bps=10, slippage_bps=10):
    """Long-only SMA20/50; signal at close, simulated fill at next open."""
    if market not in MARKETS:
        raise ValueError("unsupported_replay_market")
    cash = Decimal(str(initial_cash))
    fee = Decimal(str(fee_bps)) / 10000
    slip = Decimal(str(slippage_bps)) / 10000
    if not all(v.is_finite() for v in (cash, fee, slip)) or cash <= 0 or not 0 <= fee < 1 or not 0 <= slip < 1:
        raise ValueError("invalid_replay_parameters")
    initial = cash
    closes = []
    fills = []
    qty = Decimal(0)
    pending = None
    previous = None
    for bar in bars:
        at = datetime.fromisoformat(str(bar["time"]).replace("Z", "+00:00"))
        op, close = (Decimal(str(bar[k])) for k in ("open", "close"))
        if at.utcoffset() is None or (previous is not None and at <= previous):
            raise ValueError("invalid_replay_bar_order")
        if not all(v.is_finite() and v > 0 for v in (op, close)):
            raise ValueError("invalid_replay_price")
        previous = at
        if pending == "buy" and not qty:
            price = op * (1 + slip)
            qty = cash // (price * (1 + fee))
            if qty:
                cash -= qty * price * (1 + fee)
                fills.append((at.isoformat(), "buy", str(qty), str(price)))
        elif pending == "sell" and qty:
            price = op * (1 - slip)
            cash += qty * price * (1 - fee)
            fills.append((at.isoformat(), "sell", str(qty), str(price)))
            qty = Decimal(0)
        closes.append(close)
        closes = closes[-50:]
        pending = None
        if len(closes) == 50:
            fast = sum(closes[-20:]) / 20
            slow = sum(closes) / 50
            pending = "buy" if fast > slow else "sell"
    equity = cash + qty * (closes[-1] if closes else 0)
    return {"mode": "REPLAY_RESEARCH", "market": market, "fills": fills,
            "cash": str(cash), "open_quantity": str(qty), "marked_equity": str(equity),
            "marked_pnl": str(equity - initial), "real_orders_allowed": False}
