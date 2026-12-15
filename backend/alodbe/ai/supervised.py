"""Small, causal daily-bar classification datasets and chronological evaluation."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import UTC
from statistics import fmean
from typing import Any

from alodbe.ai.contracts import TrainingDataset
from alodbe.data.base import Timeframe

FEATURES = ("return_1", "return_5", "sma_ratio_5", "sma_ratio_20", "range_pct", "volume_ratio_5")
MIN_ROWS = 240
MAX_BARS = 10_000
EQUITIES = ("bist", "nasdaq", "nyse", "xetra")
DAILY_RESEARCH_ALGORITHMS = ("lightgbm", "river", "qlib", "pytorch", "rl")


@dataclass(frozen=True, slots=True)
class Sample:
    x: dict[str, float]
    y: int
    feature_time: str
    label_time: str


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
        samples.append(
            Sample(
                x,
                int(closes[i + 1] > close),
                stamps[i].isoformat(),
                stamps[i + 1].isoformat(),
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
    split: Split, validation: list[float], test: list[float], algorithm: str, version: str
) -> dict[str, Any]:
    majority = int(sum(s.y for s in split.train) > len(split.train) / 2)
    v = _score(split.validation, validation, majority)
    t = _score(split.test, test, majority)
    passes = all(
        score["accuracy"] > score["majority_accuracy"] and score["balanced_accuracy"] > 0.5
        for score in (v, t)
    )
    return {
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
