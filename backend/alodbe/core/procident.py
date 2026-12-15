"""Process identity (PID + start time) and a single-instance lock, without psutil.

A PID alone can be reused by an unrelated process; the start-time token makes the
identity exact. Killing is refused unless the identity still matches.
"""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path


def process_start_token(pid: int) -> str | None:
    """Opaque start-time token of ``pid`` or None if the process does not exist."""
    if pid <= 0:
        return None
    if sys.platform.startswith("linux"):
        try:
            raw = Path(f"/proc/{pid}/stat").read_text(encoding="ascii", errors="replace")
        except OSError:
            return None
        # Field 22 (starttime) after the parenthesized command name.
        fields = raw[raw.rfind(")") + 2 :].split()
        return f"linux:{fields[19]}" if len(fields) > 19 else None
    if sys.platform == "win32":
        return _windows_start_token(pid)
    return None


def _windows_start_token(pid: int) -> str | None:
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        created, exited, kernel_t, user_t = (wintypes.FILETIME() for _ in range(4))
        kernel.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (
            ctypes.POINTER(wintypes.FILETIME),
        ) * 4
        kernel.GetProcessTimes.restype = wintypes.BOOL
        if not kernel.GetProcessTimes(
            handle,
            ctypes.byref(created),
            ctypes.byref(exited),
            ctypes.byref(kernel_t),
            ctypes.byref(user_t),
        ):
            return None
        code = wintypes.DWORD()
        kernel.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        if kernel.GetExitCodeProcess(handle, ctypes.byref(code)) and code.value != 259:
            return None  # STILL_ACTIVE == 259: anything else has exited
        return f"win:{(created.dwHighDateTime << 32) | created.dwLowDateTime}"
    finally:
        kernel.CloseHandle(handle)


def same_process_alive(pid: int | None, token: str | None) -> bool | None:
    """True/False if determinable; None if the identity was never recorded."""
    if not pid or not token:
        return None
    current = process_start_token(pid)
    return current is not None and current == token


def kill_verified(pid: int, token: str) -> bool:
    """Kill ``pid`` only if it is still the same process. Returns True if signalled."""
    if same_process_alive(pid, token) is not True:
        return False
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.OpenProcess(0x0001 | 0x1000, False, pid)  # TERMINATE | QUERY
        if not handle:
            return False
        try:
            return bool(kernel.TerminateProcess(handle, 1))
        finally:
            kernel.CloseHandle(handle)
    import signal

    try:
        if os.getpgid(pid) == pid:  # isolated workers lead their own process group
            os.killpg(pid, signal.SIGKILL)
        else:
            os.kill(pid, signal.SIGKILL)
    except OSError:
        return False
    return True


class InstanceLockError(RuntimeError):
    pass


class InstanceLock:
    """Exclusive OS file lock: one ALODBE process per database.

    Re-entrant inside one process (tests and restarts in-process share it).
    """

    _held: dict[str, tuple[object, int]] = {}
    _guard = threading.Lock()

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._acquired = False

    def acquire(self) -> None:
        key = str(self.path.resolve())
        with self._guard:
            if key in self._held:
                handle, count = self._held[key]
                self._held[key] = (handle, count + 1)
                self._acquired = True
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            handle = open(self.path, "a+b")  # noqa: SIM115 - held for process lifetime
            try:
                if sys.platform == "win32":
                    import msvcrt

                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                handle.close()
                raise InstanceLockError("another_alodbe_instance_uses_this_database") from exc
            handle.seek(0)
            handle.truncate()
            handle.write(f"{os.getpid()}\n".encode())
            handle.flush()
            self._held[key] = (handle, 1)
            self._acquired = True

    def release(self) -> None:
        if not self._acquired:
            return
        key = str(self.path.resolve())
        with self._guard:
            handle, count = self._held.get(key, (None, 0))
            self._acquired = False
            if handle is None:
                return
            if count > 1:
                self._held[key] = (handle, count - 1)
                return
            del self._held[key]
            try:
                if sys.platform == "win32":
                    import msvcrt

                    handle.seek(0)  # type: ignore[attr-defined]
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)  # type: ignore[attr-defined]
            except OSError:
                pass
            handle.close()  # type: ignore[attr-defined]


__all__ = [
    "InstanceLock",
    "InstanceLockError",
    "kill_verified",
    "process_start_token",
    "same_process_alive",
]
