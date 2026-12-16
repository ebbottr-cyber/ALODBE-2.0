"""Measured host-memory admission control for one research workload per backend.

This is an admission gate, not a hard memory limit or a reservation of physical RAM.
It neither controls nor stops existing services. Unknown measurements fail closed.
"""

from __future__ import annotations

import ctypes
import sys
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

MIB = 1024 * 1024


@dataclass(frozen=True, slots=True)
class MemorySample:
    total_bytes: int
    available_bytes: int

    def __post_init__(self) -> None:
        if not 0 <= self.available_bytes <= self.total_bytes or self.total_bytes <= 0:
            raise ValueError("invalid_host_memory_sample")


def probe_memory() -> MemorySample | None:
    """Windows physical memory or Linux MemAvailable; not a cgroup measurement."""
    try:
        if sys.platform == "win32":

            class MemoryStatus(ctypes.Structure):
                _fields_ = [
                    ("length", ctypes.c_uint32),
                    ("memory_load", ctypes.c_uint32),
                    ("total_phys", ctypes.c_uint64),
                    ("avail_phys", ctypes.c_uint64),
                    ("total_pagefile", ctypes.c_uint64),
                    ("avail_pagefile", ctypes.c_uint64),
                    ("total_virtual", ctypes.c_uint64),
                    ("avail_virtual", ctypes.c_uint64),
                    ("avail_extended_virtual", ctypes.c_uint64),
                ]

            status = MemoryStatus()
            status.length = ctypes.sizeof(status)
            function = ctypes.WinDLL("kernel32", use_last_error=True).GlobalMemoryStatusEx
            function.argtypes = [ctypes.POINTER(MemoryStatus)]
            function.restype = ctypes.c_int
            if function(ctypes.byref(status)):
                return MemorySample(status.total_phys, status.avail_phys)
        elif sys.platform.startswith("linux"):
            values = {}
            for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
                name, _, value = line.partition(":")
                if name in ("MemTotal", "MemAvailable"):
                    fields = value.split()
                    if len(fields) != 2 or fields[1] != "kB":
                        return None
                    values[name] = int(fields[0]) * 1024
            return MemorySample(values["MemTotal"], values["MemAvailable"])
    except (OSError, ValueError, KeyError, AttributeError):
        return None
    return None


class ResearchBlocked(ValueError):
    """Admission refused; no research work should start."""


class ResearchGate:
    def __init__(
        self,
        min_available_mib: int = 2048,
        max_used_pct: int = 85,
        probe: Callable[[], MemorySample | None] | None = None,
    ) -> None:
        if not 512 <= min_available_mib <= 1024 * 1024 or not 1 <= max_used_pct <= 95:
            raise ValueError("invalid_research_memory_thresholds")
        self._min_mib = min_available_mib
        self._max_pct = max_used_pct
        self._probe = probe if probe is not None else probe_memory
        self._lock = threading.Lock()
        self._active: tuple[str, str] | None = None

    def _measurement(self) -> tuple[MemorySample | None, str]:
        try:
            sample = self._probe()
        except (OSError, ValueError):
            sample = None
        if sample is None:
            return None, "HOST_MEMORY_UNKNOWN"
        if sample.available_bytes < self._min_mib * MIB:
            return sample, "HOST_MEMORY_HEADROOM_LOW"
        used = sample.total_bytes - sample.available_bytes
        if used * 100 >= sample.total_bytes * self._max_pct:
            return sample, "HOST_MEMORY_USAGE_HIGH"
        return sample, "READY"

    def emergency(self) -> str | None:
        """Reason to stop a *running* workload: headroom below half the admission minimum.

        Unknown measurement does not stop a running job (it was admitted measured);
        the worker's own memory cap still applies.
        """
        try:
            sample = self._probe()
        except (OSError, ValueError):
            return None
        if sample is not None and sample.available_bytes < (self._min_mib // 2) * MIB:
            return "HOST_MEMORY_CRITICAL"
        return None

    def acquire(self, kind: str) -> str:
        if kind not in (
            "training",
            "artifact_inference",
            "simulation",
            "data_quality",
            "optimization",
            "cross_asset",
            "technical_scan",
        ):
            raise ValueError("invalid_research_workload")
        with self._lock:
            if self._active is not None:
                raise ResearchBlocked("RESEARCH_WORKER_BUSY")
            _, reason = self._measurement()
            if reason != "READY":
                raise ResearchBlocked(reason)
            token = uuid4().hex
            self._active = (token, kind)
            return token

    def recheck(self, token: str) -> None:
        with self._lock:
            if self._active is None or self._active[0] != token:
                raise ResearchBlocked("RESEARCH_LEASE_NOT_OWNED")
            _, reason = self._measurement()
            if reason != "READY":
                raise ResearchBlocked(reason)

    def release(self, token: str) -> None:
        with self._lock:
            if self._active is not None and self._active[0] == token:
                self._active = None

    @contextmanager
    def reserve(self, kind: str) -> Iterator[str]:
        token = self.acquire(kind)
        try:
            yield token
        finally:
            self.release(token)

    def status(self) -> dict:
        with self._lock:
            sample, memory_reason = self._measurement()
            active = self._active[1] if self._active else None
            return {
                "scope": "single_backend_research_admission",
                "active_workload": active,
                "admission_allowed": active is None and memory_reason == "READY",
                "reason": "RESEARCH_WORKER_BUSY" if active else memory_reason,
                "memory_reason": memory_reason,
                "total_mib": sample.total_bytes // MIB if sample else None,
                "available_mib": sample.available_bytes // MIB if sample else None,
                "used_pct": (
                    round(100 * (1 - sample.available_bytes / sample.total_bytes), 2)
                    if sample
                    else None
                ),
                "min_available_mib": self._min_mib,
                "max_used_pct": self._max_pct,
                "hard_memory_limit": False,
                "existing_services_controlled": False,
            }
