"""CPU research adapters with snapshots; no runtime prediction or execution hooks."""

from __future__ import annotations

from collections.abc import Sequence
from copy import deepcopy
from importlib.metadata import version
from typing import Any

from alodbe.ai.contracts import TrainingDataset, TrainingResult
from alodbe.ai.supervised import FEATURES, Sample, _score, economics, evaluate, make_split


def _fixed_parameters(params: dict[str, Any]) -> None:
    if params:
        raise ValueError("supervised_v1_requires_fixed_default_parameters")


def _matrix(rows: Sequence[Sample]):
    import numpy as np

    return np.asarray([[s.x[f] for f in FEATURES] for s in rows], dtype=np.float64)


def calibration_partition(
    train: tuple[Sample, ...],
) -> tuple[tuple[Sample, ...], tuple[Sample, ...]]:
    split = len(train) * 4 // 5
    fit, calibration = train[: split - 1], train[split:]
    if len({row.y for row in fit}) != 2 or len({row.y for row in calibration}) != 2:
        raise ValueError("calibration_requires_both_label_classes")
    return fit, calibration


def fit_calibration(margins: Sequence[float], rows: Sequence[Sample]) -> dict:
    """Regularized logistic calibration on a purged suffix of the training data."""
    import numpy as np

    scores = np.asarray(margins, dtype=np.float64)
    labels = np.asarray([row.y for row in rows], dtype=np.float64)
    mean, scale = float(scores.mean()), max(1e-12, float(scores.std()))
    x = np.clip((scores - mean) / scale, -20, 20)
    slope, intercept = 0.0, 0.0
    for _ in range(300):
        residual = 1 / (1 + np.exp(-np.clip(slope * x + intercept, -40, 40))) - labels
        slope = max(0.0, slope - 0.05 * (float((x * residual).mean()) + 0.001 * slope))
        intercept -= 0.05 * float(residual.mean())
    return {
        "method": "logistic_margin",
        "mean": mean,
        "scale": scale,
        "slope": slope,
        "intercept": intercept,
        "rows": len(rows),
    }


def calibrated(margins: Sequence[float], calibration: dict) -> list[float]:
    import numpy as np

    x = np.clip((np.asarray(margins) - calibration["mean"]) / calibration["scale"], -20, 20)
    values = np.clip(x * calibration["slope"] + calibration["intercept"], -40, 40)
    return (1 / (1 + np.exp(-values))).tolist()


def train_lightgbm(params: dict[str, Any], dataset: TrainingDataset) -> TrainingResult:
    _fixed_parameters(params)
    split = make_split(dataset)
    import lightgbm as lgb

    fit, calibration_rows = calibration_partition(split.train)
    train = lgb.Dataset(_matrix(fit), label=[s.y for s in fit], feature_name=list(FEATURES))
    model = lgb.train(
        {
            "objective": "binary",
            "learning_rate": 0.05,
            "num_leaves": 15,
            "max_depth": 4,
            "min_data_in_leaf": 10,
            "num_threads": 1,
            "device_type": "cpu",
            "deterministic": True,
            "force_col_wise": True,
            "seed": 42,
            "verbosity": -1,
        },
        train,
        num_boost_round=60,
    )

    def margins(rows: Sequence[Sample]) -> list[float]:
        return model.predict(_matrix(rows), raw_score=True, num_threads=1).tolist()

    calibration = fit_calibration(margins(calibration_rows), calibration_rows)
    metrics = evaluate(
        split,
        calibrated(margins(split.validation), calibration),
        calibrated(margins(split.test), calibration),
        "lightgbm",
        version("lightgbm"),
        market_id=dataset.market_id,
    )
    metrics.update(
        feature_importance=dict(
            zip(
                FEATURES,
                model.feature_importance(importance_type="gain").tolist(),
                strict=True,
            )
        ),
        calibration=calibration,
        fit_rows=len(fit),
    )
    return TrainingResult(
        metrics,
        research_artifact={
            "format": "lightgbm_native_text_v1",
            "features": list(FEATURES),
            "model": model.model_to_string(),
            "calibration": calibration,
        },
    )


def train_xgboost(params: dict[str, Any], dataset: TrainingDataset) -> TrainingResult:
    _fixed_parameters(params)
    split = make_split(dataset)
    import xgboost as xgb

    def matrix(rows: Sequence[Sample], *, labeled: bool = False):
        return xgb.DMatrix(
            _matrix(rows),
            label=[s.y for s in rows] if labeled else None,
            feature_names=list(FEATURES),
            nthread=1,
        )

    fit, calibration_rows = calibration_partition(split.train)
    model = xgb.train(
        {
            "objective": "binary:logistic",
            "tree_method": "hist",
            "device": "cpu",
            "nthread": 1,
            "max_depth": 4,
            "eta": 0.05,
            "min_child_weight": 5,
            "seed": 42,
        },
        matrix(fit, labeled=True),
        num_boost_round=60,
    )

    def margins(rows: Sequence[Sample]) -> list[float]:
        return model.predict(matrix(rows), output_margin=True).tolist()

    calibration = fit_calibration(margins(calibration_rows), calibration_rows)
    metrics = evaluate(
        split,
        calibrated(margins(split.validation), calibration),
        calibrated(margins(split.test), calibration),
        "xgboost",
        xgb.__version__,
        market_id=dataset.market_id,
    )
    importance = model.get_score(importance_type="gain")
    metrics.update(
        feature_importance={name: float(importance.get(name, 0.0)) for name in FEATURES},
        calibration=calibration,
        fit_rows=len(fit),
        device="cpu",
        training_threads=1,
    )
    return TrainingResult(
        metrics,
        research_artifact={
            "format": "xgboost_native_json_v1",
            "features": list(FEATURES),
            "model": model.save_raw(raw_format="json").decode("utf-8"),
            "calibration": calibration,
        },
    )


def train_river(params: dict[str, Any], dataset: TrainingDataset) -> TrainingResult:
    _fixed_parameters(params)
    split = make_split(dataset)
    from river import drift, linear_model, optim, preprocessing

    scaler = preprocessing.StandardScaler()
    classifier = linear_model.LogisticRegression(optimizer=optim.SGD(0.01))
    # Labels from the training partition arrive in chronological order.
    # The scaler and classifier are frozen for validation and test predictions.
    for sample in split.train:
        scaler.learn_one(sample.x)
        classifier.learn_one(scaler.transform_one(sample.x), bool(sample.y))

    def probabilities(rows):
        return [float(classifier.predict_proba_one(scaler.transform_one(s.x))[True]) for s in rows]

    metrics = evaluate(
        split,
        probabilities(split.validation),
        probabilities(split.test),
        "river",
        version("river"),
        market_id=dataset.market_id,
    )
    # Test-only prequential replay. Apply each label only when its next bar has arrived,
    # and keep the production-facing frozen snapshot independent of these updates.
    online_scaler, online_classifier = deepcopy(scaler), deepcopy(classifier)
    detector = drift.ADWIN()
    pending = None
    issued, updates, drift_times = [], 0, []
    for row in split.test:
        if pending is not None:
            previous, probability = pending
            if previous.label_time > row.feature_time:
                raise ValueError("river_label_arrived_out_of_order")
            detector.update(int((probability >= 0.5) != bool(previous.y)))
            if detector.drift_detected:
                drift_times.append(row.feature_time)
            online_scaler.learn_one(previous.x)
            online_classifier.learn_one(online_scaler.transform_one(previous.x), bool(previous.y))
            updates += 1
        probability = float(
            online_classifier.predict_proba_one(online_scaler.transform_one(row.x))[True]
        )
        issued.append(probability)
        pending = row, probability
    majority = int(sum(row.y for row in split.train) > len(split.train) / 2)
    metrics["prequential_test"] = {
        **_score(split.test, issued, majority),
        "applied_delayed_labels": updates,
        "drift_detector": "ADWIN",
        "drift_events": drift_times,
        "economic": economics(split.test, issued, dataset.market_id),
    }
    metrics["online_updates"] = len(split.train)
    metrics["live_online_updates_enabled"] = False
    artifact = {
        "format": "river_logistic_snapshot_v1",
        "features": list(FEATURES),
        "means": {f: float(scaler.means.get(f, 0.0)) for f in FEATURES},
        "variances": {f: float(scaler.vars.get(f, 0.0)) for f in FEATURES},
        "weights": {f: float(classifier.weights.get(f, 0.0)) for f in FEATURES},
        "intercept": float(classifier.intercept),
    }
    return TrainingResult(metrics, research_artifact=artifact)
