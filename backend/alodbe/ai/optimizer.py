"""V2.0.023 strategy optimization: walk-forward, out-of-sample, never auto-activated.

Pure Python (no Optuna: it is not in the hash-locked Windows dependency set). A small,
fixed parameter grid per strategy family is searched on training windows only; each
choice is scored on the following, embargoed validation window. The final test window
(the last ``TEST_FRACTION`` of the bars) is used once, after the choice is fixed, to
compare the candidate with the baseline under normal and doubled costs, a Monte Carlo
resampling of its trades and per-regime results. The result is a report and a
decision; the active strategy is never changed here.

Execution model (no look-ahead): a signal from bar ``t``'s close fills at bar ``t+1``'s
open; stops are checked against later bars' lows (a gap below fills at the open).
Long-only: short selling is not evaluated by this engine.
"""

from __future__ import annotations

import itertools
import math
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

TEST_FRACTION = 0.2
FOLDS = 4
EMBARGO_BARS = 5
MIN_TRADES = 10
MIN_BARS = 400
MONTE_CARLO_RUNS = 1000
STRESS_COST_MULTIPLIER = 2.0


@dataclass(frozen=True, slots=True)
class Bar:
    open: float
    high: float
    low: float
    close: float


# ------------------------------------------------------------------- indicators
def sma(values: Sequence[float], n: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    total = 0.0
    for i, v in enumerate(values):
        total += v
        if i >= n:
            total -= values[i - n]
        if i >= n - 1:
            out[i] = total / n
    return out


def atr(bars: Sequence[Bar], n: int = 14) -> list[float | None]:
    trs = [
        b.high - b.low
        if i == 0
        else max(b.high - b.low, abs(b.high - bars[i - 1].close), abs(b.low - bars[i - 1].close))
        for i, b in enumerate(bars)
    ]
    return sma(trs, n)


def rsi(closes: Sequence[float], n: int = 14) -> list[float | None]:
    out: list[float | None] = [None] * len(closes)
    gains = losses = 0.0
    for i in range(1, len(closes)):
        change = closes[i] - closes[i - 1]
        g, loss = max(change, 0.0), max(-change, 0.0)
        if i <= n:
            gains += g
            losses += loss
            if i == n:
                gains, losses = gains / n, losses / n
            else:
                continue
        else:
            gains = (gains * (n - 1) + g) / n
            losses = (losses * (n - 1) + loss) / n
        out[i] = 100.0 if losses == 0 else 100 - 100 / (1 + gains / losses)
    return out


# ------------------------------------------------------------------- strategies
# A family maps parameters to a per-bar target position (1 = long, 0 = flat), computed
# from data up to and including that bar only.
Family = Callable[[Sequence[Bar], dict[str, Any]], list[int]]


def _trend(bars: Sequence[Bar], p: dict[str, Any]) -> list[int]:
    closes = [b.close for b in bars]
    fast, slow = sma(closes, p["fast"]), sma(closes, p["slow"])
    return [int(f is not None and s is not None and f > s) for f, s in zip(fast, slow, strict=True)]


def _momentum(bars: Sequence[Bar], p: dict[str, Any]) -> list[int]:
    n = p["lookback"]
    return [
        int(i >= n and bars[i].close / bars[i - n].close - 1 > p["threshold"])
        for i in range(len(bars))
    ]


def _mean_reversion(bars: Sequence[Bar], p: dict[str, Any]) -> list[int]:
    values = rsi([b.close for b in bars], 14)
    out, held = [], 0
    for v in values:
        if v is not None:
            if not held and v < p["rsi_buy"]:
                held = 1
            elif held and v > p["rsi_exit"]:
                held = 0
        out.append(held)
    return out


def _breakout(bars: Sequence[Bar], p: dict[str, Any]) -> list[int]:
    out, held = [], 0
    n, m = p["entry"], p["exit"]
    for i, b in enumerate(bars):
        if i >= n and not held and b.close > max(x.high for x in bars[i - n : i]):
            held = 1
        elif i >= m and held and b.close < min(x.low for x in bars[i - m : i]):
            held = 0
        out.append(held)
    return out


def _volatility_adaptive(bars: Sequence[Bar], p: dict[str, Any]) -> list[int]:
    """Trend entries only while volatility is below its own longer-run level."""
    base = _trend(bars, {"fast": 20, "slow": 50})
    short, long_ = atr(bars, 14), atr(bars, p["vol_window"])
    return [
        int(t and s is not None and lg is not None and s <= lg * p["vol_cap"])
        for t, s, lg in zip(base, short, long_, strict=True)
    ]


FAMILIES: dict[str, tuple[Family, dict[str, list[Any]]]] = {
    "trend_following": (_trend, {"fast": [10, 20, 30], "slow": [50, 100, 150]}),
    "momentum": (_momentum, {"lookback": [20, 60, 120], "threshold": [0.0, 0.05]}),
    "mean_reversion": (_mean_reversion, {"rsi_buy": [25, 30, 35], "rsi_exit": [50, 60]}),
    "breakout": (_breakout, {"entry": [20, 55], "exit": [10, 20]}),
    "volatility_adaptive": (_volatility_adaptive, {"vol_window": [50, 100], "vol_cap": [1.0, 1.3]}),
}
#: Risk parameters searched for every family.
RISK_GRID = {"atr_stop": [2.0, 3.0], "trailing": [False, True]}
NOT_EVALUATED = {
    "multi_timeframe": "needs a second, aligned timeframe source; not configured",
    "ml_ensemble": "no trained, promoted model with live inference to ensemble",
}


def grid(family: str) -> list[dict[str, Any]]:
    space = {**FAMILIES[family][1], **RISK_GRID}
    keys = list(space)
    return [dict(zip(keys, combo, strict=True)) for combo in itertools.product(*space.values())]


# ------------------------------------------------------------------- backtest
@dataclass(frozen=True, slots=True)
class Trade:
    entry_bar: int
    exit_bar: int
    ret: float  # net of costs, as a fraction of the entry notional


def backtest(
    bars: Sequence[Bar],
    target: Sequence[int],
    start: int,
    end: int,
    params: dict[str, Any],
    cost_per_side: float,
) -> list[Trade]:
    """Trades whose entry decision falls in [start, end); exits may run to ``end``."""
    vol = atr(bars, 14)
    trades: list[Trade] = []
    pos = None  # (entry_bar, entry_price, stop)
    for i in range(max(start, 1), min(end, len(bars))):
        prev = i - 1
        bar = bars[i]
        if pos is not None:
            entry_bar, entry_price, stop = pos
            exit_price = None
            if bar.open <= stop:
                exit_price = bar.open
            elif bar.low <= stop:
                exit_price = stop
            elif not target[prev]:
                exit_price = bar.open
            if exit_price is not None:
                ret = exit_price / entry_price * (1 - cost_per_side) / (1 + cost_per_side) - 1
                trades.append(Trade(entry_bar, i, ret))
                pos = None
            elif params["trailing"] and vol[i] is not None:
                pos = (entry_bar, entry_price, max(stop, bar.close - params["atr_stop"] * vol[i]))
        if pos is None and target[prev] and vol[prev] is not None and i < end - 1:
            price = bar.open
            pos = (i, price, price - params["atr_stop"] * vol[prev])
    if pos is not None:  # close at the window's last close
        last = min(end, len(bars)) - 1
        ret = bars[last].close / pos[1] * (1 - cost_per_side) / (1 + cost_per_side) - 1
        trades.append(Trade(pos[0], last, ret))
    return trades


def metrics(trades: Sequence[Trade], bars_in_window: int, periods_per_year: float) -> dict:
    n = len(trades)
    if n == 0:
        return {"trades": 0, "net_return": 0.0, "status": "NO_TRADES"}
    equity, peak, max_dd = 1.0, 1.0, 0.0
    for t in trades:
        equity *= 1 + t.ret
        peak = max(peak, equity)
        max_dd = max(max_dd, 1 - equity / peak)
    rets = [t.ret for t in trades]
    wins = [r for r in rets if r > 0]
    losses = [-r for r in rets if r <= 0]
    mean = sum(rets) / n
    sd = math.sqrt(sum((r - mean) ** 2 for r in rets) / (n - 1)) if n > 1 else 0.0
    dsd = math.sqrt(sum(min(r, 0.0) ** 2 for r in rets) / n)
    years = max(bars_in_window / periods_per_year, 1e-9)
    per_year = n / years
    net = equity - 1
    cagr = equity ** (1 / years) - 1 if equity > 0 else -1.0
    return {
        "trades": n,
        "net_return": round(net, 6),
        "cagr": round(cagr, 6),
        "win_rate": round(len(wins) / n, 4),
        "profit_factor": round(sum(wins) / sum(losses), 4) if losses else None,
        "expectancy": round(mean, 6),
        "sharpe": round(mean / sd * math.sqrt(per_year), 4) if sd else None,
        "sortino": round(mean / dsd * math.sqrt(per_year), 4) if dsd else None,
        "max_drawdown": round(max_dd, 6),
        "calmar": round(cagr / max_dd, 4) if max_dd else None,
    }


def score(m: dict) -> float:
    """Composite risk-adjusted score; never total profit alone."""
    if m["trades"] < MIN_TRADES:
        return -math.inf
    sharpe = m["sharpe"] or 0.0
    sortino = min(m["sortino"] or 0.0, 5.0)
    calmar = min(m["calmar"] or 0.0, 5.0)
    pf = min(m["profit_factor"] or 5.0, 5.0)
    penalty = max(0.0, m["max_drawdown"] - 0.3) * 10
    return 0.35 * sharpe + 0.25 * sortino + 0.2 * calmar + 0.2 * math.log(max(pf, 1e-6)) - penalty


def monte_carlo(trades: Sequence[Trade], runs: int = MONTE_CARLO_RUNS, seed: int = 7) -> dict:
    """Bootstrap of the trade sequence: loss probability and drawdown tail."""
    if len(trades) < MIN_TRADES:
        return {"status": "INSUFFICIENT_TRADES"}
    rng = random.Random(seed)
    rets = [t.ret for t in trades]
    finals, dds = [], []
    for _ in range(runs):
        equity = peak = 1.0
        dd = 0.0
        for r in rng.choices(rets, k=len(rets)):
            equity *= 1 + r
            peak = max(peak, equity)
            dd = max(dd, 1 - equity / peak)
        finals.append(equity - 1)
        dds.append(dd)
    dds.sort()
    return {
        "runs": runs,
        "probability_of_loss": round(sum(f <= 0 for f in finals) / runs, 4),
        "max_drawdown_p95": round(dds[int(runs * 0.95) - 1], 6),
    }


def regimes(bars: Sequence[Bar]) -> list[str]:
    """Bull/bear/sideways by 50 vs 200 SMA and slope; high/low vol by ATR% median."""
    closes = [b.close for b in bars]
    s50, s200, vol = sma(closes, 50), sma(closes, 200), atr(bars, 14)
    pct = [v / c if v else None for v, c in zip(vol, closes, strict=True)]
    known = sorted(p for p in pct if p is not None)
    median = known[len(known) // 2] if known else 0.0
    out = []
    for i in range(len(bars)):
        if s50[i] is None or s200[i] is None or i < 20 or s50[i - 20] is None:
            out.append("unknown")
            continue
        slope = s50[i] / s50[i - 20] - 1
        trend = (
            "bull"
            if s50[i] > s200[i] and slope > 0
            else "bear"
            if s50[i] < s200[i] and slope < 0
            else "sideways"
        )
        out.append(f"{trend}/{'high_vol' if (pct[i] or 0) > median else 'low_vol'}")
    return out


# ------------------------------------------------------------------- walk-forward
def optimize(
    bars: Sequence[Bar],
    families: Sequence[str],
    *,
    cost_per_side: float,
    periods_per_year: float,
    baseline: tuple[str, dict[str, Any]] = ("trend_following", {"fast": 20, "slow": 50}),
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    n = len(bars)
    if n < MIN_BARS:
        return {"decision": "BLOCKED", "reasons": [f"insufficient_bars:{n}<{MIN_BARS}"]}
    test_start = int(n * (1 - TEST_FRACTION))
    dev_end = test_start - EMBARGO_BARS  # embargo between development and final test
    fold_len = dev_end // (FOLDS + 1)
    folds = [
        (fold_len * (k + 1), fold_len * (k + 1) + EMBARGO_BARS, fold_len * (k + 2))
        for k in range(FOLDS)
    ]
    report: dict[str, Any] = {
        "bars": n,
        "final_test_window": [test_start, n],
        "embargo_bars": EMBARGO_BARS,
        "folds": [{"train": [0, a], "validate": [b, c]} for a, b, c in folds],
        "cost_per_side": cost_per_side,
        "families": {},
        "not_evaluated": NOT_EVALUATED,
    }
    best_family = None
    for family in families:
        fn, _ = FAMILIES[family]
        candidates = grid(family)
        targets: dict[str, list[int]] = {}
        chosen, oos = [], []
        for train_end, val_start, val_end in folds:
            # Choose on the training window only (expanding, data before val_start).
            ranked = []
            for params in candidates:
                key = repr(sorted(params.items()))
                if key not in targets:
                    targets[key] = fn(bars[:dev_end], params)  # never sees the final test
                trades = backtest(bars, targets[key], 0, train_end, params, cost_per_side)
                ranked.append((score(metrics(trades, train_end, periods_per_year)), key, params))
            ranked.sort(key=lambda x: x[0], reverse=True)
            top_score, key, params = ranked[0]
            if top_score == -math.inf:
                chosen.append(None)
                oos.append({"trades": 0, "status": "NO_VALID_PARAMETERS"})
                continue
            trades = backtest(bars, targets[key], val_start, val_end, params, cost_per_side)
            chosen.append(key)
            oos.append({**metrics(trades, val_end - val_start, periods_per_year), "params": params})
        picks = [c for c in chosen if c is not None]
        stability = max((picks.count(c) for c in set(picks)), default=0) / FOLDS
        oos_scores = [score(m) if m.get("trades") else -math.inf for m in oos]
        finite = [s for s in oos_scores if s != -math.inf]
        summary = {
            "grid_size": len(candidates),
            "validation": oos,
            "parameter_stability": round(stability, 4),
            "mean_validation_score": round(sum(finite) / len(finite), 4) if finite else None,
        }
        if picks:
            final_key = max(set(picks), key=lambda c: (picks.count(c), -picks.index(c)))
            summary["selected_params"] = next(
                p
                for c, p in zip(chosen, [o.get("params") for o in oos], strict=True)
                if c == final_key
            )
        report["families"][family] = summary
        if progress:
            progress(family)
        if summary.get("mean_validation_score") is not None and (
            best_family is None
            or summary["mean_validation_score"]
            > report["families"][best_family]["mean_validation_score"]
        ):
            best_family = family
    if best_family is None:
        report.update(decision="REJECTED", reasons=["no_family_with_valid_out_of_sample_trades"])
        return report

    # Final test: used once, after the choice is fixed.
    params = report["families"][best_family]["selected_params"]
    fn = FAMILIES[best_family][0]
    target = fn(bars, params)
    test_trades = backtest(bars, target, test_start, n, params, cost_per_side)
    stressed = backtest(bars, target, test_start, n, params, cost_per_side * STRESS_COST_MULTIPLIER)
    base_family, base_params = baseline
    base_target = FAMILIES[base_family][0](bars, base_params)
    base_risk = {"atr_stop": 3.0, "trailing": False, **base_params}
    base_trades = backtest(bars, base_target, test_start, n, base_risk, cost_per_side)
    span = n - test_start
    candidate = metrics(test_trades, span, periods_per_year)
    base = metrics(base_trades, span, periods_per_year)
    stress = metrics(stressed, span, periods_per_year)
    buy_hold = bars[-1].close / bars[test_start].open - 1
    labels = regimes(bars)
    by_regime: dict[str, list[Trade]] = {}
    for t in test_trades:
        by_regime.setdefault(labels[t.entry_bar - 1], []).append(t)
    mc = monte_carlo(test_trades)
    reasons = []
    if candidate["trades"] < MIN_TRADES:
        reasons.append(f"final_test_trades_below_{MIN_TRADES}")
    if candidate["net_return"] <= 0:
        reasons.append("final_test_not_profitable_after_costs")
    if stress["net_return"] <= 0:
        reasons.append("not_profitable_with_doubled_costs")
    if (candidate.get("sharpe") or -math.inf) <= (base.get("sharpe") or 0.0):
        reasons.append("not_better_than_baseline_sharpe")
    if (candidate.get("profit_factor") or 0) < 1.1 and candidate.get("profit_factor") is not None:
        reasons.append("profit_factor_below_1.1")
    if mc.get("probability_of_loss", 1.0) > 0.35:
        reasons.append("monte_carlo_loss_probability_above_0.35")
    if report["families"][best_family]["parameter_stability"] < 0.5:
        reasons.append("parameters_unstable_across_folds")
    report.update(
        selected_family=best_family,
        selected_params=params,
        final_test={
            "candidate": candidate,
            "baseline": {"family": base_family, "params": base_params, **base},
            "buy_and_hold_return": round(buy_hold, 6),
            "cost_stress": {"multiplier": STRESS_COST_MULTIPLIER, **stress},
            "monte_carlo": mc,
            "by_regime": {
                k: metrics(v, span, periods_per_year) for k, v in sorted(by_regime.items())
            },
        },
        decision="CANDIDATE_BETTER" if not reasons else "REJECTED",
        reasons=reasons,
        # Advice only: the active strategy is never switched by an optimization run.
        active_strategy_changed=False,
        activation="operator_review_required",
    )
    return report
