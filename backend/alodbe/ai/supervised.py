"""Small, causal daily-bar classification datasets and chronological evaluation."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import UTC
from statistics import fmean, pstdev
from typing import Any

from alodbe.ai.contracts import TrainingDataset
from alodbe.data.base import Timeframe

FEATURES = ("return_1", "return_5", "sma_ratio_5", "sma_ratio_20", "range_pct", "volume_ratio_5")
MIN_ROWS = 240
MAX_BARS = 10_000
EQUITIES = ("bist", "nasdaq", "nyse", "xetra")
DAILY_RESEARCH_ALGORITHMS = ("lightgbm", "xgboost", "river", "qlib", "pytorch", "rl")
EQUITY_COST_BPS_PER_SIDE = {"bist": 15, "nasdaq": 7, "nyse": 7, "xetra": 10}
MIN_ECONOMIC_TRADES = 20


@dataclass(frozen=True, slots=True)
class Sample:
    x: dict[str, float]
    y: int
    feature_time: str
    label_time: str
    next_session_return: float


@dataclass(frozen=True, slots=True)
class Split:
    train: tuple[Sample, ...]
    validation: tuple[Sample, ...]
    test: tuple[Sample, ...]
    dataset_sha256: str


def make_split(dataset: TrainingDataset) -> Split:
    if dataset.market_id not in EQUITIES or dataset.timeframe != "1d":
        raise ValueError("equity_daily_training_only")
    bars = dataset.candles
    if len(bars) > MAX_BARS or len(bars) < MIN_ROWS + 21:
        raise ValueError("training_requires_261_to_10000_daily_bars")
    closes = []
    volumes = []
    stamps = []
    digest = hashlib.sha256()
    digest.update(json.dumps([dataset.market_id, dataset.adapter_id, dataset.symbol]).encode())
    for bar in bars:
        if (
            bar.symbol != dataset.symbol
            or bar.timeframe is not Timeframe.D1
            or bar.open_time.utcoffset() is None
        ):
            raise ValueError("training_bar_identity_mismatch")
        stamp = bar.open_time.astimezone(UTC)
        if stamps and (stamp - stamps[-1]).total_seconds() < 86400:
            raise ValueError("training_daily_bars_overlap_or_unordered")
        c, v = float(bar.close), float(bar.volume)
        if not math.isfinite(c) or c <= 0 or not math.isfinite(v) or v < 0:
            raise ValueError("invalid_training_bar")
        closes.append(c)
        volumes.append(v)
        stamps.append(stamp)
        digest.update(
            json.dumps(
                [
                    stamp.isoformat(),
                    str(bar.open),
                    str(bar.high),
                    str(bar.low),
                    str(bar.close),
                    str(bar.volume),
                ]
            ).encode()
        )
        digest.update(b"\n")

    samples = []
    for i in range(19, len(bars) - 1):
        close = closes[i]
        avg_vol = fmean(volumes[i - 4 : i + 1])
        x = dict(
            zip(
                FEATURES,
                (
                    close / closes[i - 1] - 1,
                    close / closes[i - 5] - 1,
                    close / fmean(closes[i - 4 : i + 1]) - 1,
                    close / fmean(closes[i - 19 : i + 1]) - 1,
                    (float(bars[i].high) - float(bars[i].low)) / close,
                    volumes[i] / avg_vol - 1 if avg_vol > 0 else 0.0,
                ),
                strict=True,
            )
        )
        if not all(math.isfinite(v) for v in x.values()):
            raise ValueError("nonfinite_features")
        next_return = float(bars[i + 1].close / bars[i + 1].open - 1)
        if not math.isfinite(next_return):
            raise ValueError("nonfinite_research_return")
        samples.append(
            Sample(
                x,
                int(closes[i + 1] > close),
                stamps[i].isoformat(),
                stamps[i + 1].isoformat(),
                next_return,
            )
        )
    a = len(samples) * 60 // 100
    b = len(samples) * 80 // 100
    # Purge the boundary row: its next-bar label touches the following partition.
    train, validation, test = tuple(samples[: a - 1]), tuple(samples[a : b - 1]), tuple(samples[b:])
    if min(len(train), len(validation), len(test)) < 40:
        raise ValueError("insufficient_chronological_partition")
    if any(len({s.y for s in part}) != 2 for part in (train, validation, test)):
        raise ValueError("both_label_classes_required_in_each_partition")
    return Split(train, validation, test, digest.hexdigest())


def _score(rows: tuple[Sample, ...], probabilities: list[float], majority: int) -> dict[str, float]:
    if len(rows) != len(probabilities):
        raise ValueError("prediction_count_mismatch")
    if any(not math.isfinite(p) or not 0 <= p <= 1 for p in probabilities):
        raise ValueError("invalid_probability")
    labels = [s.y for s in rows]
    predictions = [int(p >= 0.5) for p in probabilities]
    n = len(labels)
    correct = sum(a == b for a, b in zip(labels, predictions, strict=True))
    positive = sum(labels)
    negative = n - positive
    tp = sum(a == b == 1 for a, b in zip(labels, predictions, strict=True))
    tn = sum(a == b == 0 for a, b in zip(labels, predictions, strict=True))
    return {
        "rows": n,
        "accuracy": correct / n,
        "majority_accuracy": sum(y == majority for y in labels) / n,
        "balanced_accuracy": (tp / positive + tn / negative) / 2,
        "brier_loss": fmean((p - y) ** 2 for p, y in zip(probabilities, labels, strict=True)),
    }


def evaluate(
    split: Split,
    validation: list[float],
    test: list[float],
    algorithm: str,
    version: str,
    *,
    market_id: str | None = None,
) -> dict[str, Any]:
    majority = int(sum(s.y for s in split.train) > len(split.train) / 2)
    v = _score(split.validation, validation, majority)
    t = _score(split.test, test, majority)
    passes = all(
        score["accuracy"] > score["majority_accuracy"] and score["balanced_accuracy"] > 0.5
        for score in (v, t)
    )
    result = {
        "algorithm": algorithm,
        "library_version": version,
        "dataset_sha256": split.dataset_sha256,
        "feature_schema": "daily_direction_v1",
        "train_rows": len(split.train),
        "train_last_label": split.train[-1].label_time,
        "validation_first_feature": split.validation[0].feature_time,
        "validation_last_label": split.validation[-1].label_time,
        "test_first_feature": split.test[0].feature_time,
        "test_last_label": split.test[-1].label_time,
        "validation": v,
        "test": t,
        "baseline_gate": "PASS" if passes else "FAIL",
        "artifact_persisted": False,
        "execution_authorized": False,
        "research_only": True,
    }

    if market_id is not None:
        economic = {
            "validation": economics(split.validation, validation, market_id),
            "test": economics(split.test, test, market_id),
        }
        result["economic"] = economic
        result["economic_gate"] = "PASS" if all(p["passed"] for p in economic.values()) else "FAIL"
    return result


def _returns_metrics(returns: list[float], trades: int, active: list[float]) -> dict[str, Any]:
    equity = peak = 1.0
    drawdown = 0.0
    for change in returns:
        equity *= 1 + change
        peak = max(peak, equity)
        drawdown = max(drawdown, 1 - equity / peak)
    mean = fmean(returns)
    sd = pstdev(returns)
    downside = math.sqrt(fmean(min(value, 0) ** 2 for value in returns))
    wins = sum(value for value in active if value > 0)
    losses = -sum(value for value in active if value < 0)
    return {
        "trades": trades,
        "net_return": equity - 1,
        "max_drawdown": drawdown,
        "sharpe": mean / sd * math.sqrt(252) if sd else None,
        "sortino": mean / downside * math.sqrt(252) if downside else None,
        "profit_factor": wins / losses if losses else None,
        "expectancy": fmean(active) if active else None,
    }


def economics(
    rows: tuple[Sample, ...],
    probabilities: list[float],
    market_id: str,
) -> dict[str, Any]:
    cost_bps = EQUITY_COST_BPS_PER_SIDE[market_id]

    def score(selected: list[bool], multiplier: int) -> dict[str, Any]:
        cost = cost_bps * multiplier / 10_000
        returns = [
            (1 + row.next_session_return) * (1 - cost) / (1 + cost) - 1 if take else 0.0
            for row, take in zip(rows, selected, strict=True)
        ]
        return _returns_metrics(
            returns,
            sum(selected),
            [value for value, take in zip(returns, selected, strict=True) if take],
        )

    selection = [p >= 0.5 for p in probabilities]
    model = score(selection, 1)
    baseline = score([True] * len(rows), 1)
    stressed = score(selection, 2)
    passed = (
        model["trades"] >= MIN_ECONOMIC_TRADES
        and model["net_return"] > max(0, baseline["net_return"])
        and stressed["net_return"] > 0
        and model["max_drawdown"] <= min(0.2, baseline["max_drawdown"])
    )
    return {
        "method": "next_session_open_to_close_long_or_cash",
        "cost_bps_per_side": cost_bps,
        "model": model,
        "baseline": baseline,
        "double_cost": stressed,
        "passed": passed,
    }
