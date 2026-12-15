"""Run one research workload in a child process with a wall-clock and memory cap.

The parent polls the child's *peak* resident memory (Linux ``VmHWM``, Windows
``PeakWorkingSetSize``) so a spike between two polls is still detected on the next
poll. The child is killed as soon as the cap, the deadline or a host-memory
emergency is detected. This is a polled cap, not a kernel-enforced reservation:
the child can briefly exceed it by what it allocates within one poll interval.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

MIB = 1024 * 1024
POLL_SECONDS = 0.1


class IsolatedWorkerError(RuntimeError):
    """The child did not finish normally; ``reason`` is a stable machine code."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True, slots=True)
class WorkerLimits:
    timeout_seconds: float
    max_rss_mib: int

    def __post_init__(self) -> None:
        if not 1 <= self.timeout_seconds <= 24 * 3600:
            raise ValueError("invalid_worker_timeout")
        if not 64 <= self.max_rss_mib <= 256 * 1024:
            raise ValueError("invalid_worker_memory_limit")


@dataclass(frozen=True, slots=True)
class WorkerOutcome:
    stdout: bytes
    stderr: bytes
    peak_rss_mib: float
    elapsed_seconds: float


def _linux_peak_rss(pid: int) -> int | None:
    try:
        text = Path(f"/proc/{pid}/status").read_text(encoding="ascii", errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        if line.startswith("VmHWM:"):
            fields = line.split()
            if len(fields) == 3 and fields[2] == "kB":
                return int(fields[1]) * 1024
    return None


def _windows_peak_rss(process: subprocess.Popen) -> int | None:
    class Counters(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.c_uint32),
            ("page_fault_count", ctypes.c_uint32),
            ("peak_working_set_size", ctypes.c_size_t),
            ("working_set_size", ctypes.c_size_t),
            ("quota_peak_paged_pool_usage", ctypes.c_size_t),
            ("quota_paged_pool_usage", ctypes.c_size_t),
            ("quota_peak_non_paged_pool_usage", ctypes.c_size_t),
            ("quota_non_paged_pool_usage", ctypes.c_size_t),
            ("pagefile_usage", ctypes.c_size_t),
            ("peak_pagefile_usage", ctypes.c_size_t),
        ]

    try:
        handle = int(process._handle)  # type: ignore[attr-defined]  # full-access handle
        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        function = ctypes.WinDLL("kernel32", use_last_error=True).K32GetProcessMemoryInfo
        function.argtypes = [ctypes.c_void_p, ctypes.POINTER(Counters), ctypes.c_uint32]
        function.restype = ctypes.c_int
        if function(handle, ctypes.byref(counters), counters.cb):
            return max(counters.peak_working_set_size, counters.peak_pagefile_usage)
    except (OSError, AttributeError, ValueError):
        return None
    return None


def peak_rss_bytes(process: subprocess.Popen) -> int | None:
    if sys.platform == "win32":
        return _windows_peak_rss(process)
    if sys.platform.startswith("linux"):
        return _linux_peak_rss(process.pid)
    return None


def _reap(process: subprocess.Popen) -> tuple[int | None, int | None]:
    """Return (exit code, exact peak RSS bytes if known).

    On POSIX the child is reaped with ``wait4`` so the kernel's ``ru_maxrss`` (KiB on
    Linux) covers the whole lifetime, including the last interval before exit.
    """
    if hasattr(os, "wait4") and sys.platform.startswith("linux") and process.returncode is None:
        try:
            pid, status, usage = os.wait4(process.pid, os.WNOHANG)
        except ChildProcessError:
            return process.poll(), None
        if pid == 0:
            return None, None
        process.returncode = os.waitstatus_to_exitcode(status)
        return process.returncode, usage.ru_maxrss * 1024
    return process.poll(), None


def child_environment() -> dict[str, str]:
    """No ALODBE settings (tokens, paths) reach the child; BLAS threads are bounded."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("ALODBE_")}
    env.update(
        OMP_NUM_THREADS="1",
        OPENBLAS_NUM_THREADS="1",
        MKL_NUM_THREADS="1",
        NUMBA_NUM_THREADS="1",
        PYTHONDONTWRITEBYTECODE="1",
    )
    return env


def run_isolated(
    argv: Sequence[str],
    payload: bytes,
    limits: WorkerLimits,
    host_emergency: Callable[[], str | None] | None = None,
    max_output_bytes: int = 16 * MIB,
) -> WorkerOutcome:
    """Run ``argv`` with ``payload`` on stdin; raise :class:`IsolatedWorkerError` on any limit.

    Output goes to temporary files, never pipes, so a chatty child cannot deadlock.
    Unknown memory measurement fails closed (``worker_memory_unmeasurable``).
    """
    started = time.monotonic()
    peak = 0
    with (
        tempfile.TemporaryFile() as stdin,
        tempfile.TemporaryFile() as stdout,
        tempfile.TemporaryFile() as stderr,
    ):
        stdin.write(payload)
        stdin.seek(0)
        try:
            process = subprocess.Popen(
                list(argv), stdin=stdin, stdout=stdout, stderr=stderr, env=child_environment()
            )
        except OSError as exc:
            raise IsolatedWorkerError("worker_unavailable", str(exc)) from exc
        reason = None
        unmeasured = 0
        try:
            while True:
                # Sample before reaping: after exit the measurement must still be exact.
                sample = peak_rss_bytes(process)
                code, final_peak = _reap(process)
                if final_peak is not None:
                    sample = max(sample or 0, final_peak)
                if sample is not None:
                    peak = max(peak, sample)
                    unmeasured = 0
                elif code is None:
                    unmeasured += 1
                if code is not None:
                    if sys.platform == "win32":  # the handle stays valid after exit
                        peak = max(peak, peak_rss_bytes(process) or 0)
                    if peak > limits.max_rss_mib * MIB:
                        # Exceeded between polls: the result is not trusted either.
                        reason = "worker_memory_limit_exceeded"
                    break
                if peak > limits.max_rss_mib * MIB:
                    reason = "worker_memory_limit_exceeded"
                elif time.monotonic() - started > limits.timeout_seconds:
                    reason = "worker_timeout"
                elif unmeasured * POLL_SECONDS > 5:
                    reason = "worker_memory_unmeasurable"
                elif host_emergency is not None and (emergency := host_emergency()):
                    reason = f"worker_stopped_{emergency.lower()}"
                if reason:
                    break
                time.sleep(POLL_SECONDS)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=30)
        elapsed = time.monotonic() - started
        stdout.seek(0)
        out = stdout.read(max_output_bytes + 1)
        stderr.seek(0)
        err = stderr.read(64 * 1024)
    if reason:
        raise IsolatedWorkerError(reason, err[-4000:].decode("utf-8", errors="replace"))
    if process.returncode != 0:
        raise IsolatedWorkerError("worker_failed", err[-4000:].decode("utf-8", errors="replace"))
    if len(out) > max_output_bytes:
        raise IsolatedWorkerError("worker_output_limit")
    return WorkerOutcome(out, err, round(peak / MIB, 1), round(elapsed, 3))


__all__ = [
    "IsolatedWorkerError",
    "WorkerLimits",
    "WorkerOutcome",
    "child_environment",
    "peak_rss_bytes",
    "run_isolated",
]
