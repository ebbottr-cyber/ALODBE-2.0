"""Run one research workload in a child process tree with a wall-clock and memory cap.

Windows: the child is created suspended, assigned to a Job Object with a kernel
enforced job-wide memory limit (``JOB_OBJECT_LIMIT_JOB_MEMORY``) and
``KILL_ON_JOB_CLOSE``, then resumed, so every grandchild is inside the job, counted
in ``PeakJobMemoryUsed`` and killed with it. If the job cannot be set up the run
fails closed (``worker_job_object_unavailable``).

Linux: the child leads its own session/process group; the parent polls the peak of
the child (``VmHWM``) and the summed RSS of the whole group, and kills the whole
group at the end (also on success: no orphaned grandchildren survive).

The child is killed as soon as the cap, the deadline or a host-memory emergency is
detected. On Linux this is a polled cap: the tree can briefly exceed it by what it
allocates within one poll interval.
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


def _linux_group_rss(pgid: int) -> int:
    """Current summed RSS of every process in process group ``pgid`` (bytes)."""
    total = 0
    try:
        entries = os.listdir("/proc")
    except OSError:
        return 0
    for entry in entries:
        if not entry.isdigit():
            continue
        try:
            stat = Path(f"/proc/{entry}/stat").read_text(encoding="ascii", errors="replace")
            fields = stat[stat.rfind(")") + 2 :].split()
            if int(fields[2]) != pgid:
                continue
            for line in Path(f"/proc/{entry}/status").read_text().splitlines():
                if line.startswith("VmRSS:"):
                    total += int(line.split()[1]) * 1024
                    break
        except (OSError, ValueError, IndexError):
            continue
    return total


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


class _WindowsJob:
    """Job Object owning the whole worker tree (memory limit, kill on close)."""

    def __init__(self, max_bytes: int) -> None:
        from ctypes import wintypes

        class IoCounters(ctypes.Structure):
            _fields_ = [(n, ctypes.c_ulonglong) for n in ("r", "w", "o", "rb", "wb", "ob")]

        class Basic(ctypes.Structure):
            _fields_ = [
                ("per_process_user_time_limit", ctypes.c_int64),
                ("per_job_user_time_limit", ctypes.c_int64),
                ("limit_flags", wintypes.DWORD),
                ("minimum_working_set_size", ctypes.c_size_t),
                ("maximum_working_set_size", ctypes.c_size_t),
                ("active_process_limit", wintypes.DWORD),
                ("affinity", ctypes.c_size_t),
                ("priority_class", wintypes.DWORD),
                ("scheduling_class", wintypes.DWORD),
            ]

        class Extended(ctypes.Structure):
            _fields_ = [
                ("basic", Basic),
                ("io", IoCounters),
                ("process_memory_limit", ctypes.c_size_t),
                ("job_memory_limit", ctypes.c_size_t),
                ("peak_process_memory_used", ctypes.c_size_t),
                ("peak_job_memory_used", ctypes.c_size_t),
            ]

        self._Extended = Extended
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
        k.CreateJobObjectW.restype = wintypes.HANDLE
        k.SetInformationJobObject.argtypes = (
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
        )
        k.QueryInformationJobObject.argtypes = (
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.c_void_p,
        )
        k.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        k.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
        k.CloseHandle.argtypes = (wintypes.HANDLE,)
        self._k = k
        self.handle = k.CreateJobObjectW(None, None)
        if not self.handle:
            raise OSError("CreateJobObjectW failed")
        info = Extended()
        # JOB_MEMORY | DIE_ON_UNHANDLED_EXCEPTION | KILL_ON_JOB_CLOSE
        info.basic.limit_flags = 0x200 | 0x400 | 0x2000
        info.job_memory_limit = max_bytes
        if not k.SetInformationJobObject(self.handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
            self.close()
            raise OSError("SetInformationJobObject failed")

    def assign_and_resume(self, process: subprocess.Popen) -> None:
        from ctypes import wintypes

        handle = int(process._handle)  # type: ignore[attr-defined]
        if not self._k.AssignProcessToJobObject(self.handle, handle):
            raise OSError("AssignProcessToJobObject failed")
        ntdll = ctypes.WinDLL("ntdll")
        ntdll.NtResumeProcess.argtypes = (wintypes.HANDLE,)
        ntdll.NtResumeProcess.restype = ctypes.c_long
        if ntdll.NtResumeProcess(handle) != 0:
            raise OSError("NtResumeProcess failed")

    def peak_bytes(self) -> int | None:
        info = self._Extended()
        if self._k.QueryInformationJobObject(
            self.handle, 9, ctypes.byref(info), ctypes.sizeof(info), None
        ):
            return int(info.peak_job_memory_used)
        return None

    def terminate(self) -> None:
        if self.handle:
            self._k.TerminateJobObject(self.handle, 1)

    def close(self) -> None:
        if self.handle:
            self._k.CloseHandle(self.handle)  # KILL_ON_JOB_CLOSE: nothing survives
            self.handle = None


def _kill_group(pid: int) -> None:
    import signal

    try:
        os.killpg(pid, signal.SIGKILL)
    except (OSError, AttributeError):
        pass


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
    on_spawn: Callable[[int], None] | None = None,
) -> WorkerOutcome:
    """Run ``argv`` with ``payload`` on stdin; raise :class:`IsolatedWorkerError` on any limit.

    Output goes to temporary files, never pipes, so a chatty child cannot deadlock.
    Unknown memory measurement fails closed (``worker_memory_unmeasurable``).
    ``on_spawn(pid)`` lets the caller record the worker identity (orphan recovery).
    """
    started = time.monotonic()
    peak = 0
    limit_bytes = limits.max_rss_mib * MIB
    windows = sys.platform == "win32"
    linux = sys.platform.startswith("linux")
    with (
        tempfile.TemporaryFile() as stdin,
        tempfile.TemporaryFile() as stdout,
        tempfile.TemporaryFile() as stderr,
    ):
        stdin.write(payload)
        stdin.seek(0)
        job: _WindowsJob | None = None
        kwargs: dict = {}
        if windows:
            kwargs["creationflags"] = 0x00000004  # CREATE_SUSPENDED until it is in the job
        else:
            kwargs["start_new_session"] = True  # own process group = the whole tree
        try:
            process = subprocess.Popen(
                list(argv),
                stdin=stdin,
                stdout=stdout,
                stderr=stderr,
                env=child_environment(),
                **kwargs,
            )
        except OSError as exc:
            raise IsolatedWorkerError("worker_unavailable", str(exc)) from exc
        reason = None
        unmeasured = 0
        try:
            if windows:
                try:
                    job = _WindowsJob(limit_bytes)
                    job.assign_and_resume(process)
                except OSError as exc:
                    process.kill()
                    process.wait(timeout=30)
                    raise IsolatedWorkerError("worker_job_object_unavailable", str(exc)) from exc
            if on_spawn is not None:
                on_spawn(process.pid)
            while True:
                # Sample before reaping: after exit the measurement must still be exact.
                sample = peak_rss_bytes(process)
                if job is not None:
                    tree = job.peak_bytes()
                    sample = None if tree is None else max(sample or 0, tree)
                elif linux and process.poll() is None:
                    sample = max(sample or 0, _linux_group_rss(process.pid))
                code, final_peak = _reap(process)
                if final_peak is not None:
                    sample = max(sample or 0, final_peak)
                if sample is not None:
                    peak = max(peak, sample)
                    unmeasured = 0
                elif code is None:
                    unmeasured += 1
                if code is not None:
                    if windows:  # the handle stays valid after exit
                        peak = max(peak, peak_rss_bytes(process) or 0)
                        if job is not None:
                            peak = max(peak, job.peak_bytes() or 0)
                    if peak > limit_bytes:
                        # Exceeded between polls: the result is not trusted either.
                        reason = "worker_memory_limit_exceeded"
                    elif code != 0 and job is not None and peak >= limit_bytes * 0.98:
                        # The kernel refused allocations at the job memory limit.
                        reason = "worker_memory_limit_exceeded"
                    break
                if peak > limit_bytes:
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
            if job is not None:
                job.terminate()
                job.close()
            elif not windows:
                _kill_group(process.pid)  # grandchildren never outlive the run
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
