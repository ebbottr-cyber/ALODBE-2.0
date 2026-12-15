"""Descriptors of the eight AI Academy tools.

None of the adapters below is implemented in FOUNDATION V2.0.001; their status will read
``not_installed`` or ``installed_adapter_pending`` until a real adapter lands.
"""

from __future__ import annotations

from alodbe.ai.contracts import AIIntegration, Capability, IntegrationDescriptor

C = Capability


class FreqAIIntegration(AIIntegration):
    descriptor = IntegrationDescriptor(
        id="freqai",
        name="FreqAI (freqtrade)",
        role="Adaptive model training/retraining pipeline for crypto strategies",
        python_modules=("freqtrade",),
        install_hint="pip install freqtrade  (separate environment recommended)",
        capabilities=(C.TRAIN, C.PREDICT, C.FEATURE_PIPELINE),
        license="GPL-3.0",
        notes=(
            "Run as an isolated worker process; GPL code is not imported into the core.",
            "Live trading features of freqtrade must stay disabled (dry-run only).",
        ),
    )


class LightGBMIntegration(AIIntegration):
    descriptor = IntegrationDescriptor(
        id="lightgbm",
        name="LightGBM",
        role="Gradient boosted trees for tabular signal models",
        python_modules=("lightgbm",),
        install_hint="pip install -e .[ai-lightgbm]",
        capabilities=(C.TRAIN, C.PREDICT),
        license="MIT",
    )


class RiverIntegration(AIIntegration):
    descriptor = IntegrationDescriptor(
        id="river",
        name="River Online ML",
        role="Incremental / online learning on streaming candles",
        python_modules=("river",),
        install_hint="pip install -e .[ai-river]",
        capabilities=(C.TRAIN, C.PREDICT, C.ONLINE_UPDATE),
        license="BSD-3-Clause",
    )


class QlibIntegration(AIIntegration):
    descriptor = IntegrationDescriptor(
        id="qlib",
        name="Microsoft Qlib",
        role="Quant research platform: factor/alpha research for equity markets",
        python_modules=("qlib",),
        install_hint="pip install -e .[ai-qlib]",
        capabilities=(C.TRAIN, C.PREDICT, C.BACKTEST, C.FEATURE_PIPELINE),
        license="MIT",
        notes=("Requires Qlib-formatted data built from free sources.",),
    )


class PyTorchIntegration(AIIntegration):
    descriptor = IntegrationDescriptor(
        id="pytorch",
        name="PyTorch",
        role="Deep learning models (sequence models, custom networks)",
        python_modules=("torch",),
        install_hint="pip install -e .[ai-torch]  (CPU wheels recommended on the VPS)",
        capabilities=(C.TRAIN, C.PREDICT),
        license="BSD-3-Clause",
    )


class ReinforcementLearningIntegration(AIIntegration):
    descriptor = IntegrationDescriptor(
        id="rl",
        name="Reinforcement Learning (Gymnasium + Stable-Baselines3)",
        role="Policy learning in simulated paper-trading environments",
        python_modules=("gymnasium", "stable_baselines3"),
        install_hint="pip install -e .[ai-rl]",
        capabilities=(C.TRAIN, C.PREDICT),
        license="MIT",
        notes=("Environments must simulate against the paper ledger, never a live venue.",),
    )


class VectorBTIntegration(AIIntegration):
    descriptor = IntegrationDescriptor(
        id="vectorbt",
        name="VectorBT",
        role="Vectorized backtesting and parameter sweeps",
        python_modules=("vectorbt",),
        install_hint="pip install -e .[ai-vectorbt]",
        capabilities=(C.BACKTEST,),
        license="Apache-2.0 with Commons Clause",
    )


class NautilusTraderIntegration(AIIntegration):
    descriptor = IntegrationDescriptor(
        id="nautilus",
        name="NautilusTrader",
        role="Event-driven backtesting / execution simulation",
        python_modules=("nautilus_trader",),
        install_hint="pip install -e .[ai-nautilus]",
        capabilities=(C.BACKTEST, C.EXECUTION_SIMULATION),
        license="LGPL-3.0",
        notes=("Only backtest/sandbox components; no live venue clients are configured.",),
    )


ALL_INTEGRATIONS: tuple[type[AIIntegration], ...] = (
    FreqAIIntegration,
    LightGBMIntegration,
    RiverIntegration,
    QlibIntegration,
    PyTorchIntegration,
    ReinforcementLearningIntegration,
    VectorBTIntegration,
    NautilusTraderIntegration,
)
