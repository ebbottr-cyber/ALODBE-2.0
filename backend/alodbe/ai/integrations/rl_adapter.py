"""PPO research on a historical long/cash environment, no order or ledger access."""

from __future__ import annotations

import math
import random
from datetime import UTC
from importlib.metadata import version
from typing import Any

from alodbe.ai.contracts import TrainingDataset, TrainingResult
from alodbe.ai.integrations.torch_adapter import fit_scaler, normalized
from alodbe.ai.supervised import FEATURES, make_split

FEE = 0.001
SLIPPAGE = 0.002
STEPS = 2048
SEED = 42


def make_env(rows, bars, means, scales):
    """A fresh environment starts in cash. Observe close, act at next observed open."""
    import gymnasium as gym
    import numpy as np

    transitions = []
    for sample in rows:
        current = bars[sample.feature_time]
        following = bars[sample.label_time]
        overnight = float(following.open / current.close)
        intraday = float(following.close / following.open)
        if not all(math.isfinite(r) and 0.01 <= r <= 100 for r in (overnight, intraday)):
            raise ValueError("rl_extreme_or_invalid_price_ratio")
        transitions.append((overnight, intraday))

    class HistoricalEnv(gym.Env):
        metadata = {"render_modes": []}

        def __init__(self):
            self.action_space = gym.spaces.Discrete(2)
            self.observation_space = gym.spaces.Box(
                low=-10.0, high=10.0, shape=(len(FEATURES) + 1,), dtype=np.float32
            )
            self.i = 0
            self.held = False
            self.log_equity = 0.0
            self.peak = 0.0
            self.drawdown = 0.0
            self.trades = 0

        def _observation(self):
            if self.i >= len(rows):
                return np.zeros(len(FEATURES) + 1, dtype=np.float32)
            features = normalized(rows[self.i], means, scales)
            return np.asarray([*features, float(self.held)], dtype=np.float32)

        def reset(self, *, seed=None, options=None):
            super().reset(seed=seed)
            self.i = 0
            self.held = False
            self.log_equity = self.peak = self.drawdown = 0.0
            self.trades = 0
            return self._observation(), {}

        def step(self, action):
            if self.i >= len(rows) or not self.action_space.contains(action):
                raise ValueError("invalid_rl_transition")
            target = bool(action)
            overnight, intraday = transitions[self.i]
            factor = overnight if self.held else 1.0
            if target != self.held:
                self.trades += 1
                if target:
                    factor /= (1 + SLIPPAGE) * (1 + FEE)
                else:
                    factor *= (1 - SLIPPAGE) * (1 - FEE)
            if target:
                factor *= intraday
            reward = math.log(factor)
            self.log_equity += reward
            if not math.isfinite(self.log_equity) or abs(self.log_equity) > 100:
                raise ValueError("rl_equity_outside_research_bounds")
            self.peak = max(self.peak, self.log_equity)
            self.drawdown = max(self.drawdown, 1 - math.exp(self.log_equity - self.peak))
            self.held = target
            self.i += 1
            info = {
                "return_pct": math.expm1(self.log_equity) * 100,
                "max_drawdown_pct": self.drawdown * 100,
                "trades": self.trades,
                "open_position": self.held,
            }
            return self._observation(), reward, self.i == len(rows), False, info

    return HistoricalEnv()


def evaluate_policy(env, action_fn):
    obs, _ = env.reset(seed=SEED)
    done = False
    while not done:
        obs, _, done, truncated, info = env.step(action_fn(obs))
        done = done or truncated
    return info


def train_rl(params: dict[str, Any], dataset: TrainingDataset) -> TrainingResult:
    if params:
        raise ValueError("supervised_v1_requires_fixed_default_parameters")
    split = make_split(dataset)
    import numpy as np
    import torch
    from stable_baselines3 import PPO

    means, scales = fit_scaler(split.train)
    # make_split emits canonical UTC timestamps, including offset normalization.
    bars = {b.open_time.astimezone(UTC).isoformat(): b for b in dataset.candles}

    def env_for(rows):
        return make_env(rows, bars, means, scales)

    threads = torch.get_num_threads()
    py_rng = random.getstate()
    np_rng = np.random.get_state()
    train_env = env_for(split.train)
    try:
        torch.set_num_threads(1)
        with torch.random.fork_rng(devices=[]):
            agent = PPO(
                "MlpPolicy",
                train_env,
                device="cpu",
                seed=SEED,
                n_steps=64,
                batch_size=32,
                n_epochs=4,
                gamma=0.99,
                policy_kwargs={"net_arch": [16, 16]},
                verbose=0,
            )
            agent.learn(total_timesteps=STEPS)

            def evaluate_part(rows):
                env = env_for(rows)
                try:
                    result = evaluate_policy(
                        env, lambda obs: int(agent.predict(obs, deterministic=True)[0].item())
                    )
                    result["cash_reference_return_pct"] = 0.0
                    long_reference = evaluate_policy(env, lambda _: 1)
                    result["long_reference_return_pct"] = long_reference["return_pct"]
                    return result
                finally:
                    env.close()

            validation = evaluate_part(split.validation)
            test = evaluate_part(split.test)
            state = {k: v.detach().cpu().tolist() for k, v in agent.policy.state_dict().items()}
    finally:
        train_env.close()
        random.setstate(py_rng)
        np.random.set_state(np_rng)
        torch.set_num_threads(threads)

    passes = all(
        result["return_pct"] > max(0.0, result["long_reference_return_pct"])
        for result in (validation, test)
    )
    metrics = {
        "algorithm": "rl",
        "library_version": version("stable-baselines3"),
        "dataset_sha256": split.dataset_sha256,
        "train_rows": len(split.train),
        "train_last_label": split.train[-1].label_time,
        "validation_first_feature": split.validation[0].feature_time,
        "validation_last_label": split.validation[-1].label_time,
        "test_first_feature": split.test[0].feature_time,
        "test_last_label": split.test[-1].label_time,
        "portfolio_validation": validation,
        "portfolio_test": test,
        "baseline_gate": "PASS" if passes else "FAIL",
        "training_steps": STEPS,
        "fee_bps": FEE * 10000,
        "slippage_bps": SLIPPAGE * 10000,
        "fractional_all_in_simulation": True,
        "terminal_liquidation": False,
        "liquidity_verified": False,
        "corporate_actions_verified": False,
        "research_only": True,
        "execution_authorized": False,
        "artifact_persisted": False,
    }
    artifact = {
        "format": "ppo_policy_snapshot_v1",
        "features": list(FEATURES),
        "means": means,
        "scales": scales,
        "net_arch": [16, 16],
        "observation_clip": 10.0,
        "state": state,
    }
    return TrainingResult(metrics, research_artifact=artifact)
