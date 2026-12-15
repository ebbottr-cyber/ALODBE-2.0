"""Optional CPU-only research adapters. Research snapshots only; no runtime prediction or execution hooks."""

from __future__ import annotations

from importlib.metadata import version
from typing import Any

from alodbe.ai.contracts import TrainingDataset, TrainingResult
from alodbe.ai.supervised import FEATURES, evaluate, make_split


def _fixed_parameters(params: dict[str, Any]) -> None:
    if params:
        raise ValueError("supervised_v1_requires_fixed_default_parameters")


def train_lightgbm(params: dict[str, Any], dataset: TrainingDataset) -> TrainingResult:
    _fixed_parameters(params)
    split = make_split(dataset)
    import lightgbm as lgb
    import numpy as np

    def matrix(rows):
        return np.asarray([[s.x[f] for f in FEATURES] for s in rows], dtype=np.float64)

    train = lgb.Dataset(matrix(split.train), label=[s.y for s in split.train])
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
    validation = model.predict(matrix(split.validation), num_threads=1).tolist()
    test = model.predict(matrix(split.test), num_threads=1).tolist()
    metrics = evaluate(split, validation, test, "lightgbm", version("lightgbm"))
    artifact = {
        "format": "lightgbm_native_text_v1",
        "features": list(FEATURES),
        "model": model.model_to_string(),
    }
    return TrainingResult(metrics, research_artifact=artifact)


def train_river(params: dict[str, Any], dataset: TrainingDataset) -> TrainingResult:
    _fixed_parameters(params)
    split = make_split(dataset)
    from river import linear_model, optim, preprocessing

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
        split, probabilities(split.validation), probabilities(split.test), "river", version("river")
    )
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
