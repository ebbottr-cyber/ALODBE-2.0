"""Descriptors of the AI Academy tools.

Training and simulation adapters implement bounded historical research.
No integration is authorized to trade.
"""

from __future__ import annotations

from alodbe.ai.contracts import (
    AIIntegration,
    Capability,
    IntegrationDescriptor,
    TrainingDataset,
    TrainingResult,
)
from alodbe.ai.integrations.qlib_adapter import train_qlib
from alodbe.ai.integrations.rl_adapter import train_rl
from alodbe.ai.integrations.supervised_adapters import train_lightgbm, train_river, train_xgboost
from alodbe.ai.integrations.torch_adapter import train_pytorch
from alodbe.ai.simulation import execute_replay

C = Capability


class LightGBMIntegration(AIIntegration):
    adapter_implemented = True
    descriptor = IntegrationDescriptor(
        id="lightgbm",
        name="LightGBM",
        role="Gradient boosted trees for tabular signal models",
        python_modules=("lightgbm",),
        install_hint="pip install -e .[ai-lightgbm]",
        capabilities=(C.TRAIN,),
        license="MIT",
        notes=("Historical evaluation and saved snapshots only; deployment is pending.",),
    )

    def train(self, params: dict, dataset: TrainingDataset) -> TrainingResult:
        self.ensure_ready(C.TRAIN)
        return train_lightgbm(params, dataset)


class XGBoostIntegration(AIIntegration):
    adapter_implemented = True
    descriptor = IntegrationDescriptor(
        id="xgboost",
        name="XGBoost",
        role="CPU gradient boosting with calibrated daily research",
        python_modules=("xgboost",),
        install_hint="pip install -e .[ai-xgboost]",
        capabilities=(C.TRAIN,),
        license="Apache-2.0",
        notes=("Optional isolated research dependency; no paper execution authority.",),
    )

    def train(self, params: dict, dataset: TrainingDataset) -> TrainingResult:
        self.ensure_ready(C.TRAIN)
        return train_xgboost(params, dataset)


class RiverIntegration(AIIntegration):
    adapter_implemented = True
    descriptor = IntegrationDescriptor(
        id="river",
        name="River Online ML",
        role="Incremental / online learning on streaming candles",
        python_modules=("river",),
        install_hint="pip install -e .[ai-river]",
        capabilities=(C.TRAIN,),
        license="BSD-3-Clause",
        notes=("Historical updates and frozen snapshots only; live updates are pending.",),
    )

    def train(self, params: dict, dataset: TrainingDataset) -> TrainingResult:
        self.ensure_ready(C.TRAIN)
        return train_river(params, dataset)


class QlibIntegration(AIIntegration):
    adapter_implemented = True
    descriptor = IntegrationDescriptor(
        id="qlib",
        name="Microsoft Qlib",
        role="Quant research platform: factor/alpha research for equity markets",
        python_modules=("qlib", "pandas", "sklearn", "threadpoolctl"),
        install_hint="pip install -e .[ai-qlib]",
        capabilities=(C.TRAIN,),
        license="MIT",
        notes=("Local in-memory DatasetH and ridge research; no remote data or live workflow.",),
    )

    def train(self, params: dict, dataset: TrainingDataset) -> TrainingResult:
        self.ensure_ready(C.TRAIN)
        return train_qlib(params, dataset)


class PyTorchIntegration(AIIntegration):
    adapter_implemented = True
    descriptor = IntegrationDescriptor(
        id="pytorch",
        name="PyTorch",
        role="Small CPU neural classifier for historical equity research",
        python_modules=("torch",),
        install_hint="Install CPU torch first, then pip install -e .[ai-torch]",
        capabilities=(C.TRAIN,),
        license="BSD-3-Clause",
        notes=("Fixed 16-unit hidden layer; research snapshots only.",),
    )

    def train(self, params: dict, dataset: TrainingDataset) -> TrainingResult:
        self.ensure_ready(C.TRAIN)
        return train_pytorch(params, dataset)


class ReinforcementLearningIntegration(AIIntegration):
    adapter_implemented = True
    descriptor = IntegrationDescriptor(
        id="rl",
        name="Reinforcement Learning (Gymnasium + Stable-Baselines3)",
        role="Policy learning in simulated paper-trading environments",
        python_modules=("gymnasium", "stable_baselines3", "torch", "numpy"),
        install_hint="Install CPU torch first, then pip install -e .[ai-rl]",
        capabilities=(C.TRAIN,),
        license="MIT",
        notes=("Historical long/cash simulation only; no paper ledger writes or live orders.",),
    )

    def train(self, params: dict, dataset: TrainingDataset) -> TrainingResult:
        self.ensure_ready(C.TRAIN)
        return train_rl(params, dataset)


class VectorBTIntegration(AIIntegration):
    adapter_implemented = True
    descriptor = IntegrationDescriptor(
        id="vectorbt",
        name="VectorBT",
        role="Independent vectorized fill replay of the causal equity plan",
        python_modules=("vectorbt", "numpy", "pandas"),
        install_hint="pip install -e .[ai-vectorbt]",
        capabilities=(C.BACKTEST,),
        license="Apache-2.0 with Commons Clause",
        notes=("Community version only; research replay, not commercial redistribution approval.",),
    )

    def backtest(self, plan: dict) -> dict:
        self.ensure_ready(C.BACKTEST)
        return execute_replay("vectorbt", plan)


class NautilusTraderIntegration(AIIntegration):
    adapter_implemented = True
    descriptor = IntegrationDescriptor(
        id="nautilus",
        name="NautilusTrader",
        role="Event-driven backtesting / execution simulation",
        python_modules=("nautilus_trader", "pandas"),
        install_hint="pip install -e .[ai-nautilus]",
        capabilities=(C.BACKTEST,),
        license="LGPL-3.0",
        notes=("Modeled daily-open quote replay; no real order book or live venue.",),
    )

    def backtest(self, plan: dict) -> dict:
        self.ensure_ready(C.BACKTEST)
        return execute_replay("nautilus", plan)


ALL_INTEGRATIONS: tuple[type[AIIntegration], ...] = (
    LightGBMIntegration,
    XGBoostIntegration,
    RiverIntegration,
    QlibIntegration,
    PyTorchIntegration,
    ReinforcementLearningIntegration,
    VectorBTIntegration,
    NautilusTraderIntegration,
)


#: Requested tools that are honestly NOT integrated (no adapter, never shown as ready).
NOT_INTEGRATED: tuple[dict[str, str], ...] = (
    {
        "id": "freqai",
        "name": "FreqAI",
        "state": "NOT_INTEGRATED",
        "reason": "part of the Freqtrade bot (its own exchange/order stack); excluded by the "
        "project rule against adding FreqAI and any order-capable component",
    },
)
