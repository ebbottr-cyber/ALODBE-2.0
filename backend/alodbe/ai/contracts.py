"""AI Academy integration contracts.

The AI Academy is the central place where ML / RL / backtesting tools plug in. Each tool
gets one :class:`AIIntegration` with a static descriptor and a runtime status.

Honesty rules:
* Status is derived from facts: is the Python package importable, and is an adapter that
  actually drives it implemented? READY means eligible for the declared operations,
  not that a model is trained, persisted or authorized to trade.
* Heavy packages are optional extras; detection uses ``importlib.util.find_spec`` on the
  top-level module only, so nothing heavy is imported at startup.
"""

from __future__ import annotations

import importlib.util
from abc import ABC
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from alodbe.data.base import Candle


class Capability(StrEnum):
    TRAIN = "train"
    PREDICT = "predict"
    ONLINE_UPDATE = "online_update"
    BACKTEST = "backtest"
    EXECUTION_SIMULATION = "execution_simulation"
    FEATURE_PIPELINE = "feature_pipeline"


class IntegrationStatus(StrEnum):
    #: Python package is not installed in this environment.
    NOT_INSTALLED = "not_installed"
    #: Package importable, but the ALODBE adapter for it is not implemented yet.
    INSTALLED_ADAPTER_PENDING = "installed_adapter_pending"
    #: Package importable and adapter implemented: usable.
    READY = "ready"


@dataclass(frozen=True, slots=True)
class IntegrationDescriptor:
    id: str
    name: str
    role: str
    python_modules: tuple[str, ...]  # top-level modules that must all be importable
    install_hint: str
    capabilities: tuple[Capability, ...]
    license: str
    notes: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class TrainingDataset:
    market_id: str
    symbol: str
    timeframe: str
    adapter_id: str
    candles: tuple[Candle, ...]


@dataclass(frozen=True, slots=True)
class TrainingResult:
    metrics: dict[str, Any]
    artifact_path: str | None = None
    research_artifact: dict[str, Any] | None = None


class IntegrationUnavailableError(RuntimeError):
    pass


class AIIntegration(ABC):
    descriptor: IntegrationDescriptor
    #: Set to True only in a subclass that really implements a declared operation for the tool.
    adapter_implemented: bool = False

    def package_installed(self) -> bool:
        return all(importlib.util.find_spec(m) is not None for m in self.descriptor.python_modules)

    def status(self) -> IntegrationStatus:
        if not self.package_installed():
            return IntegrationStatus.NOT_INSTALLED
        if not self.adapter_implemented:
            return IntegrationStatus.INSTALLED_ADAPTER_PENDING
        return IntegrationStatus.READY

    def supports(self, capability: Capability) -> bool:
        return capability in self.descriptor.capabilities

    def ensure_ready(self, capability: Capability) -> None:
        status = self.status()
        if status is not IntegrationStatus.READY:
            raise IntegrationUnavailableError(f"{self.descriptor.name}: {status.value}")
        if not self.supports(capability):
            raise IntegrationUnavailableError(
                f"{self.descriptor.name} does not support {capability.value}"
            )

    # --- operations (override in implemented adapters) --------------------------
    def train(self, params: dict[str, Any], dataset: TrainingDataset) -> TrainingResult:
        raise IntegrationUnavailableError(f"{self.descriptor.name}: train adapter not implemented")

    def predict(self, artifact_path: str, dataset: TrainingDataset) -> list[float]:
        raise IntegrationUnavailableError(
            f"{self.descriptor.name}: predict adapter not implemented"
        )

    def backtest(self, plan: dict[str, Any]) -> dict[str, Any]:
        raise IntegrationUnavailableError(
            f"{self.descriptor.name}: backtest adapter not implemented"
        )

    def describe(self) -> dict[str, Any]:
        d = self.descriptor
        return {
            "id": d.id,
            "name": d.name,
            "role": d.role,
            "status": self.status().value,
            "package_installed": self.package_installed(),
            "adapter_implemented": self.adapter_implemented,
            "python_modules": list(d.python_modules),
            "install_hint": d.install_hint,
            "capabilities": [c.value for c in d.capabilities],
            "license": d.license,
            "notes": list(d.notes),
        }
