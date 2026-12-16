"""Read-only held-out inference with verified Academy artifacts in the research worker."""

from __future__ import annotations

import math
from datetime import UTC
from typing import Any

from alodbe.ai.contracts import TrainingDataset
from alodbe.ai.integrations.supervised_adapters import _matrix, calibrated
from alodbe.ai.supervised import FEATURES, Sample, _score, economics, make_split

TREE_FORMATS = {"lightgbm_native_text_v1", "xgboost_native_json_v1"}


def _sigmoid(score: float) -> float:
    return 1 / (1 + math.exp(-max(-700, min(700, score))))


def _predict(artifact: dict, rows: tuple[Sample, ...]) -> list[float]:
    if artifact["features"] != list(FEATURES):
        raise ValueError("research_artifact_feature_schema_mismatch")
    format_id = artifact["format"]
    if format_id == "lightgbm_native_text_v1":
        import lightgbm as lgb

        model = lgb.Booster(model_str=artifact["model"])
        if "calibration" in artifact:
            margins = model.predict(_matrix(rows), raw_score=True, num_threads=1)
            return calibrated(margins, artifact["calibration"])
        return model.predict(_matrix(rows), num_threads=1).tolist()
    if format_id == "xgboost_native_json_v1":
        import xgboost as xgb

        model = xgb.Booster(params={"device": "cpu", "nthread": 1})
        model.load_model(bytearray(artifact["model"], "utf-8"))
        matrix = xgb.DMatrix(_matrix(rows), feature_names=list(FEATURES), nthread=1)
        return calibrated(model.predict(matrix, output_margin=True), artifact["calibration"])
    if format_id == "qlib_ridge_snapshot_v1":
        weights = artifact["weights"]
        return [
            min(1.0, max(0.0, artifact["intercept"] + sum(row.x[f] * weights[f] for f in FEATURES)))
            for row in rows
        ]
    if format_id == "river_logistic_snapshot_v1":
        weights = artifact["weights"]
        means = artifact["means"]
        scales = {name: math.sqrt(artifact["variances"][name]) for name in FEATURES}
        return [
            _sigmoid(
                artifact["intercept"]
                + sum((row.x[f] - means[f]) / scales[f] * weights[f] for f in FEATURES if scales[f])
            )
            for row in rows
        ]
    if format_id == "pytorch_mlp_snapshot_v1":
        import torch
        from torch import nn

        torch.set_num_threads(1)
        model = nn.Sequential(
            nn.Linear(len(FEATURES), artifact["hidden_units"]),
            nn.ReLU(),
            nn.Linear(artifact["hidden_units"], 1),
        )
        model.load_state_dict(
            {
                key: torch.tensor(values, dtype=torch.float32)
                for key, values in artifact["state"].items()
            }
        )
        model.eval()
        features = torch.tensor(
            [
                [
                    max(
                        -artifact["clip"],
                        min(
                            artifact["clip"],
                            (row.x[f] - artifact["means"][f]) / artifact["scales"][f],
                        ),
                    )
                    for f in FEATURES
                ]
                for row in rows
            ],
            dtype=torch.float32,
        )
        with torch.no_grad():
            return torch.sigmoid(model(features)).flatten().tolist()
    raise ValueError("research_inference_format_unsupported")


def _policy_review(dataset: TrainingDataset, test: tuple[Sample, ...], artifact: dict) -> dict:
    import torch
    from stable_baselines3 import PPO

    from alodbe.ai.integrations.rl_adapter import evaluate_policy, make_env

    torch.set_num_threads(1)
    bars = {bar.open_time.astimezone(UTC).isoformat(): bar for bar in dataset.candles}
    env = make_env(test, bars, artifact["means"], artifact["scales"])
    try:
        restored = PPO(
            "MlpPolicy",
            env,
            device="cpu",
            n_steps=64,
            batch_size=32,
            policy_kwargs={"net_arch": artifact["net_arch"]},
            verbose=0,
        )
        state = restored.policy.state_dict()
        restored.policy.load_state_dict(
            {
                key: torch.as_tensor(value, dtype=state[key].dtype)
                for key, value in artifact["state"].items()
            }
        )
        return evaluate_policy(env, lambda obs: int(restored.predict(obs, deterministic=True)[0]))
    finally:
        env.close()


def review_artifacts(
    dataset: TrainingDataset,
    expected_sha: str,
    artifacts: list[dict],
) -> dict[str, Any]:
    split = make_split(dataset)
    if split.dataset_sha256 != expected_sha:
        raise ValueError("research_inference_dataset_changed")
    report: dict[str, Any] = {
        "status": "RESEARCH_ONLY",
        "execution_authorized": False,
        "dataset_sha256": split.dataset_sha256,
        "test_rows": len(split.test),
        "test_first_feature": split.test[0].feature_time,
        "test_last_label": split.test[-1].label_time,
        "artifacts": [],
        "ensemble": None,
    }
    majority = int(sum(row.y for row in split.train) > len(split.train) / 2)
    scores = []
    for item in artifacts:
        artifact = item["artifact"]
        result = {"job_id": item["job_id"], "format": artifact["format"], "sha256": item["sha256"]}
        if artifact["format"] == "ppo_policy_snapshot_v1":
            result["policy_test"] = _policy_review(dataset, split.test, artifact)
        else:
            values = _predict(artifact, split.test)
            scores.append(values)
            result["test"] = _score(split.test, values, majority)
            result["economic_test"] = economics(split.test, values, dataset.market_id)
        report["artifacts"].append(result)
    if len(scores) == 2:
        values = [(a + b) / 2 for a, b in zip(*scores, strict=True)]
        report["ensemble"] = {
            "method": "equal_weight_calibrated_probabilities",
            "test": _score(split.test, values, majority),
            "economic_test": economics(split.test, values, dataset.market_id),
        }
    return report
