"""Qlib's in-memory dataset and ridge model, with no remote provider or workflow."""

from __future__ import annotations

import math
from importlib.metadata import version
from typing import Any

from alodbe.ai.contracts import TrainingDataset, TrainingResult
from alodbe.ai.supervised import FEATURES, evaluate, make_split


def train_qlib(params: dict[str, Any], dataset: TrainingDataset) -> TrainingResult:
    if params:
        raise ValueError("supervised_v1_requires_fixed_default_parameters")
    split = make_split(dataset)

    import pandas as pd
    from qlib.contrib.model.linear import LinearModel
    from qlib.data.dataset import DatasetH
    from qlib.data.dataset.handler import DataHandlerLP
    from threadpoolctl import threadpool_limits

    partitions = {"train": split.train, "valid": split.validation, "test": split.test}
    rows = [sample for part in partitions.values() for sample in part]
    # Use actual UTC instants, with no timezone on the Qlib index itself.
    dates = pd.to_datetime([s.feature_time for s in rows], utc=True).tz_localize(None)
    index = pd.MultiIndex.from_arrays(
        [dates, [dataset.symbol] * len(rows)], names=["datetime", "instrument"]
    )
    columns = pd.MultiIndex.from_tuples(
        [("feature", f) for f in FEATURES] + [("label", "direction")]
    )
    frame = pd.DataFrame(
        [[s.x[f] for f in FEATURES] + [s.y] for s in rows],
        index=index,
        columns=columns,
        dtype="float64",
    )
    segments = {
        name: (
            pd.Timestamp(part[0].feature_time).tz_convert(None),
            pd.Timestamp(part[-1].feature_time).tz_convert(None),
        )
        for name, part in partitions.items()
    }
    qdataset = DatasetH(handler=DataHandlerLP.from_df(frame), segments=segments)
    # Refuse any unexpected row changes or partition leakage by the data handler.
    for name, part in partitions.items():
        actual = qdataset.prepare(name, col_set=["feature", "label"], data_key=DataHandlerLP.DK_L)
        expected = pd.to_datetime([s.feature_time for s in part], utc=True).tz_localize(None)
        if not actual.index.get_level_values("datetime").equals(expected):
            raise ValueError("qlib_partition_identity_mismatch")
        if list(actual["feature"].columns) != list(FEATURES):
            raise ValueError("qlib_feature_schema_mismatch")

    model = LinearModel(estimator="ridge", alpha=0.01, fit_intercept=True, include_valid=False)

    def clipped_scores(segment: str) -> list[float]:
        values = [float(v) for v in model.predict(qdataset, segment=segment)]
        if not all(math.isfinite(v) for v in values):
            raise ValueError("nonfinite_qlib_scores")
        return [min(1.0, max(0.0, v)) for v in values]

    with threadpool_limits(limits=1):
        model.fit(qdataset)
        validation = clipped_scores("valid")
        test = clipped_scores("test")

    metrics = evaluate(
        split, validation, test, "qlib", version("pyqlib"), market_id=dataset.market_id
    )
    metrics.update(
        estimator="ridge",
        score_semantics="clipped_linear_score_not_calibrated_probability",
        qlib_dataset_segments=["train", "valid", "test"],
        external_qlib_data_used=False,
    )
    artifact = {
        "format": "qlib_ridge_snapshot_v1",
        "features": list(FEATURES),
        "weights": {f: float(v) for f, v in zip(FEATURES, model.coef_, strict=True)},
        "intercept": float(model.intercept_),
        "score_transform": "clip_0_1",
    }
    return TrainingResult(metrics, research_artifact=artifact)
