import importlib.util
import json
import math
import os
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from alodbe.ai.contracts import TrainingDataset
from alodbe.ai.supervised import evaluate, make_split
from alodbe.data.base import Candle, Timeframe

D = Decimal


def fixture_dataset():
    # Artificial deterministic observations for tests only, never market performance.
    start = datetime(2024, 1, 1, tzinfo=UTC)
    bars = []
    for i in range(350):
        price = D(100 + (i % 14 if i % 28 < 14 else 14 - i % 14))
        bars.append(
            Candle(
                "ABC",
                Timeframe.D1,
                start + timedelta(days=i),
                price,
                price + 1,
                price - 1,
                price,
                D(1000 + i % 13),
            )
        )
    return TrainingDataset("nasdaq", "ABC", "1d", "csv_nasdaq", tuple(bars))


def test_partitions_are_purged_and_future_label_does_not_change_features():
    dataset = fixture_dataset()
    first = make_split(dataset)
    assert first.train[-1].label_time < first.validation[0].feature_time
    assert first.validation[-1].label_time < first.test[0].feature_time
    bars = list(dataset.candles)
    bars[-1] = replace(bars[-1], close=D("500"), high=D("500"))
    second = make_split(replace(dataset, candles=tuple(bars)))
    assert first.train == second.train
    assert first.validation == second.validation
    assert first.test[-1].x == second.test[-1].x
    assert first.dataset_sha256 != second.dataset_sha256


def test_majority_baseline_does_not_authorize_execution():
    split = make_split(fixture_dataset())
    majority = int(sum(s.y for s in split.train) > len(split.train) / 2)
    metrics = evaluate(
        split,
        [float(majority)] * len(split.validation),
        [float(majority)] * len(split.test),
        "fixture",
        "test",
    )
    assert metrics["baseline_gate"] == "FAIL"
    assert metrics["execution_authorized"] is False
    assert metrics["artifact_persisted"] is False
    perfect = evaluate(
        split,
        [float(s.y) for s in split.validation],
        [float(s.y) for s in split.test],
        "fixture",
        "test",
    )
    assert perfect["baseline_gate"] == "PASS"
    assert perfect["execution_authorized"] is False


def test_invalid_or_insufficient_datasets_rejected():
    dataset = fixture_dataset()
    with pytest.raises(ValueError, match="equity_daily_training_only"):
        make_split(replace(dataset, market_id="binance_futures"))
    with pytest.raises(ValueError, match="261_to_10000"):
        make_split(replace(dataset, candles=dataset.candles[:100]))
    duplicate = (*dataset.candles[:-1], dataset.candles[-2])
    with pytest.raises(ValueError, match="overlap_or_unordered"):
        make_split(replace(dataset, candles=duplicate))


@pytest.mark.parametrize("algorithm", ["lightgbm", "xgboost", "river", "qlib", "pytorch"])
def test_real_optional_library_training(services, algorithm):
    module = "torch" if algorithm == "pytorch" else algorithm
    if importlib.util.find_spec(module) is None:
        required = {
            "qlib": "ALODBE_REQUIRE_QLIB_TESTS",
            "xgboost": "ALODBE_REQUIRE_XGBOOST_TESTS",
            "pytorch": "ALODBE_REQUIRE_TORCH_TESTS",
        }.get(algorithm, "ALODBE_REQUIRE_ML_TESTS")
        if os.environ.get(required) == "1":
            pytest.fail(f"required ML package missing: {algorithm}")
        pytest.skip("optional ML library not installed")
    dataset = fixture_dataset()
    root = services.settings.data_dir / "csv" / "nasdaq"
    root.mkdir(parents=True)
    lines = ["open_time,open,high,low,close,volume"]
    for b in dataset.candles:
        lines.append(f"{b.open_time.isoformat()},{b.open},{b.high},{b.low},{b.close},{b.volume}")
    (root / "ABC_1d.csv").write_text("\n".join(lines), encoding="utf-8")
    model = services.models.register(f"fixture-{algorithm}", algorithm, "nasdaq", {})
    job = services.training.submit(
        model["id"],
        {"adapter_id": "csv_nasdaq", "symbol": "ABC", "timeframe": "1d"},
        run_inline=True,
    )
    assert job["status"] == "succeeded", job["error"]
    metrics = job["metrics"]
    assert metrics["algorithm"] == algorithm
    assert metrics["library_version"]
    assert metrics["dataset_sha256"] == make_split(dataset).dataset_sha256
    assert metrics["execution_authorized"] is False
    assert metrics["artifact_persisted"] is True
    assert metrics["baseline_gate"] in ("PASS", "FAIL")
    assert 0 <= metrics["test"]["accuracy"] <= 1
    assert 0 <= metrics["test"]["balanced_accuracy"] <= 1
    assert metrics["validation_last_label"] < metrics["test_first_feature"]
    saved = services.models.get(model["id"])
    assert saved["metrics"] == metrics
    assert saved["artifact_path"] is None
    meta = services.training.artifact_metadata(job["id"])
    assert meta["integrity_verified"] is True
    assert meta["sha256"] == metrics["artifact_sha256"]
    assert meta["execution_authorized"] is False
    assert "payload" not in meta
    with services.db.connection() as conn:
        raw = conn.execute(
            "SELECT payload FROM ai_research_artifacts WHERE job_id=?", (job["id"],)
        ).fetchone()[0]
    artifact = json.loads(raw)
    split = make_split(dataset)
    if algorithm == "lightgbm":
        import lightgbm as lgb
        import numpy as np

        booster = lgb.Booster(model_str=artifact["model"])
        matrix = np.asarray([[s.x[f] for f in artifact["features"]] for s in split.test])
        from alodbe.ai.integrations.supervised_adapters import calibrated

        probabilities = calibrated(
            booster.predict(matrix, raw_score=True, num_threads=1), artifact["calibration"]
        )
    elif algorithm == "xgboost":
        import numpy as np
        import xgboost as xgb

        from alodbe.ai.integrations.supervised_adapters import calibrated

        assert meta["format"] == "xgboost_native_json_v1"
        booster = xgb.Booster(params={"nthread": 1, "device": "cpu"})
        booster.load_model(bytearray(artifact["model"], "utf-8"))
        matrix = xgb.DMatrix(
            np.asarray([[s.x[f] for f in artifact["features"]] for s in split.test]),
            feature_names=artifact["features"],
            nthread=1,
        )
        probabilities = calibrated(
            booster.predict(matrix, output_margin=True), artifact["calibration"]
        )
        assert set(metrics["feature_importance"]) == set(artifact["features"])
    elif algorithm == "pytorch":
        import torch
        from torch import nn

        assert meta["format"] == "pytorch_mlp_snapshot_v1"
        assert metrics["device"] == "cpu"
        model_copy = nn.Sequential(
            nn.Linear(len(artifact["features"]), artifact["hidden_units"]),
            nn.ReLU(),
            nn.Linear(artifact["hidden_units"], 1),
        )
        model_copy.load_state_dict(
            {k: torch.tensor(v, dtype=torch.float32) for k, v in artifact["state"].items()}
        )
        x = torch.tensor(
            [
                [
                    max(
                        -artifact["clip"],
                        min(
                            artifact["clip"],
                            (s.x[f] - artifact["means"][f]) / artifact["scales"][f],
                        ),
                    )
                    for f in artifact["features"]
                ]
                for s in split.test
            ],
            dtype=torch.float32,
        )
        with torch.no_grad():
            probabilities = torch.sigmoid(model_copy(x)).flatten().tolist()
    elif algorithm == "qlib":
        assert metrics["external_qlib_data_used"] is False
        assert metrics["score_semantics"] == "clipped_linear_score_not_calibrated_probability"
        assert meta["format"] == "qlib_ridge_snapshot_v1"
        probabilities = [
            min(
                1.0,
                max(
                    0.0,
                    artifact["intercept"]
                    + sum(sample.x[f] * artifact["weights"][f] for f in artifact["features"]),
                ),
            )
            for sample in split.test
        ]
    else:
        probabilities = []
        for sample in split.test:
            score = artifact["intercept"]
            for feature in artifact["features"]:
                var = artifact["variances"][feature]
                centered = sample.x[feature] - artifact["means"][feature]
                scaled = centered / math.sqrt(var) if var > 0 else 0.0
                score += artifact["weights"][feature] * scaled
            probabilities.append(1 / (1 + math.exp(-score)))
    assert sum((p - s.y) ** 2 for p, s in zip(probabilities, split.test, strict=True)) / len(
        split.test
    ) == pytest.approx(metrics["test"]["brier_loss"])
    review = services.training.review_artifact(job["id"])
    assert review["status"] == "RESEARCH_ONLY" and not review["execution_authorized"]
    assert review["artifacts"][0]["test"]["brier_loss"] == pytest.approx(
        metrics["test"]["brier_loss"]
    )
    assert metrics["economic_gate"] in ("PASS", "FAIL")
    with services.db.transaction() as conn:
        conn.execute("UPDATE ai_research_artifacts SET payload=? WHERE job_id=?", ("{}", job["id"]))
    assert not services.training.artifact_metadata(job["id"])["integrity_verified"]
    with pytest.raises(ValueError, match="research_artifact_integrity_failed"):
        services.training.review_artifact(job["id"])
    if algorithm == "river":
        assert metrics["online_updates"] == metrics["train_rows"]
        assert metrics["live_online_updates_enabled"] is False
        assert metrics["prequential_test"]["applied_delayed_labels"] == metrics["test"]["rows"] - 1
    with services.db.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM paper_orders").fetchone()[0] == 0


def require_rl():
    modules = ("torch", "gymnasium", "stable_baselines3")
    if any(importlib.util.find_spec(m) is None for m in modules):
        if os.environ.get("ALODBE_REQUIRE_TORCH_TESTS") == "1":
            pytest.fail("required RL packages missing")
        pytest.skip("optional RL packages not installed")


def test_rl_environment_is_causal_and_accounts_for_costs():
    require_rl()
    from stable_baselines3.common.env_checker import check_env

    from alodbe.ai.integrations.rl_adapter import FEE, SLIPPAGE, evaluate_policy, make_env
    from alodbe.ai.integrations.torch_adapter import fit_scaler

    dataset = fixture_dataset()
    split = make_split(dataset)
    means, scales = fit_scaler(split.train)
    bars = {b.open_time.astimezone(UTC).isoformat(): b for b in dataset.candles}
    env = make_env(split.test, bars, means, scales)
    check_env(env, warn=True)
    obs, _ = env.reset(seed=42)
    first = split.test[0]
    second = split.test[1]
    next_bar = bars[first.label_time]
    changed = dict(bars)
    changed[first.label_time] = replace(
        next_bar, open=next_bar.open * D("1.1"), high=next_bar.high * D("1.1")
    )
    other = make_env(split.test, changed, means, scales)
    other_obs, _ = other.reset(seed=42)
    assert obs.tolist() == other_obs.tolist()
    _, reward, _, _, info = env.step(1)
    expected = float(next_bar.close / next_bar.open) / ((1 + FEE) * (1 + SLIPPAGE))
    assert math.exp(reward) == pytest.approx(expected)
    assert info["trades"] == 1
    _, reward, _, _, info = env.step(0)
    expected = float(bars[second.label_time].open / bars[second.feature_time].close)
    expected *= (1 - FEE) * (1 - SLIPPAGE)
    assert math.exp(reward) == pytest.approx(expected)
    assert not info["open_position"] and info["trades"] == 2
    cash = evaluate_policy(env, lambda _: 0)
    assert cash["return_pct"] == 0 and cash["trades"] == 0
    env.close()
    other.close()


def test_real_rl_training_and_saved_policy(services):
    require_rl()
    import torch
    from stable_baselines3 import PPO

    from alodbe.ai.integrations.rl_adapter import evaluate_policy, make_env

    dataset = fixture_dataset()
    root = services.settings.data_dir / "csv" / "nasdaq"
    root.mkdir(parents=True)
    lines = ["open_time,open,high,low,close,volume"]
    for b in dataset.candles:
        lines.append(f"{b.open_time.isoformat()},{b.open},{b.high},{b.low},{b.close},{b.volume}")
    (root / "ABC_1d.csv").write_text("\n".join(lines), encoding="utf-8")
    model = services.models.register("fixture-rl", "rl", "nasdaq", {})
    job = services.training.submit(
        model["id"],
        {"adapter_id": "csv_nasdaq", "symbol": "ABC", "timeframe": "1d"},
        run_inline=True,
    )
    assert job["status"] == "succeeded", job["error"]
    metrics = job["metrics"]
    assert metrics["training_steps"] == 2048
    assert metrics["execution_authorized"] is False
    assert metrics["artifact_persisted"] is True
    assert metrics["validation_last_label"] < metrics["test_first_feature"]
    assert metrics["baseline_gate"] in ("PASS", "FAIL")
    assert metrics["portfolio_test"]["cash_reference_return_pct"] == 0.0
    meta = services.training.artifact_metadata(job["id"])
    assert meta["integrity_verified"] is True
    assert meta["format"] == "ppo_policy_snapshot_v1"
    with services.db.connection() as conn:
        raw = conn.execute(
            "SELECT payload FROM ai_research_artifacts WHERE job_id=?", (job["id"],)
        ).fetchone()[0]
        assert conn.execute("SELECT COUNT(*) FROM paper_orders").fetchone()[0] == 0
    artifact = json.loads(raw)
    split = make_split(dataset)
    bars = {b.open_time.astimezone(UTC).isoformat(): b for b in dataset.candles}
    env = make_env(split.test, bars, artifact["means"], artifact["scales"])
    threads = torch.get_num_threads()
    try:
        torch.set_num_threads(1)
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
            {k: torch.as_tensor(v, dtype=state[k].dtype) for k, v in artifact["state"].items()}
        )
        actual = evaluate_policy(
            env, lambda obs: int(restored.predict(obs, deterministic=True)[0].item())
        )
        for key, value in actual.items():
            assert value == pytest.approx(metrics["portfolio_test"][key])
    finally:
        env.close()
        torch.set_num_threads(threads)


def test_calibrated_tree_ensemble_uses_exact_frozen_dataset(services):
    if not all(importlib.util.find_spec(name) for name in ("xgboost", "lightgbm")):
        pytest.skip("optional tree libraries not installed")
    dataset = fixture_dataset()
    root = services.settings.data_dir / "csv" / "nasdaq"
    root.mkdir(parents=True)
    source = root / "ABC_1d.csv"
    header = "open_time,open,high,low,close,volume\n"
    lines = [
        f"{bar.open_time.isoformat()},{bar.open},{bar.high},{bar.low},{bar.close},{bar.volume}"
        for bar in dataset.candles
    ]
    source.write_text(header + "\n".join(lines), encoding="utf-8")
    jobs = [
        services.training.submit(
            services.models.register(name, name, "nasdaq", {})["id"],
            {"adapter_id": "csv_nasdaq", "symbol": "ABC", "timeframe": "1d"},
            run_inline=True,
        )
        for name in ("xgboost", "lightgbm")
    ]
    assert all(job["status"] == "succeeded" for job in jobs)
    job_id, other_id = (job["id"] for job in jobs)
    review = services.training.review_artifact(job_id, other_id)
    assert len(review["artifacts"]) == 2
    assert review["ensemble"]["method"] == "equal_weight_calibrated_probabilities"
    assert review["ensemble"]["economic_test"]["model"]["net_return"] <= 0
    source.write_text(
        header + "\n".join([*lines[:-1], lines[-1].rsplit(",", 1)[0] + ",5000"]),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="research_inference_dataset_changed"):
        services.training.review_artifact(job_id, other_id)
