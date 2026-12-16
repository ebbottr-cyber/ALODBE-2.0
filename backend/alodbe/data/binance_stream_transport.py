"""Read-only public stream transport for the bookTicker book.

Requires an explicitly supplied connector (``websocket.create_connection``). The
connection object is closed explicitly (websocket-client's ``WebSocket`` is not a
context manager), ``stop()`` closes the live socket so a blocked ``recv`` returns at
once, reconnects back off exponentially (2 s .. 60 s), and an HTTP 418/429 on the
handshake pauses the transport for at least 10 minutes or the server's Retry-After.
Nothing here can authenticate, sign or send an order.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable

from alodbe.data.binance_quotes import _SYMBOL

log = logging.getLogger(__name__)

STREAM_BASE = "wss://fstream.binance.com/stream?streams="
MAX_MESSAGE = 65536
MIN_DELAY = 2.0
MAX_DELAY = 60.0
RATE_LIMIT_PAUSE = 600.0


def _retry_after(exc: BaseException) -> float | None:
    """Seconds to pause for a 418/429 handshake refusal, else None."""
    if getattr(exc, "status_code", None) not in (418, 429):
        return None
    headers = getattr(exc, "resp_headers", None) or {}
    raw = ""
    if isinstance(headers, dict):
        raw = str(next((v for k, v in headers.items() if k.lower() == "retry-after"), ""))
    wait = float(raw) if raw.isdigit() else 0.0
    return max(RATE_LIMIT_PAUSE, wait)


class BinanceStreamTransport:
    def __init__(
        self,
        book,
        symbols,
        connect: Callable[..., object],
        *,
        timeout_errors: tuple[type[BaseException], ...] = (TimeoutError,),
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        symbols = tuple(sorted(set(symbols)))
        if not symbols or len(symbols) > 256 or not all(_SYMBOL.fullmatch(s) for s in symbols):
            raise ValueError("invalid_stream_symbols")
        self.book = book
        self.connect = connect
        self.url = STREAM_BASE + "/".join(s.lower() + "@bookTicker" for s in symbols)
        self.stop_event = threading.Event()
        self.symbols = frozenset(symbols)
        self._timeout_errors = timeout_errors
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._ws: object | None = None
        self._thread: threading.Thread | None = None
        self.connects = 0
        self.disconnects = 0
        self.last_error: str | None = None
        self.paused_until: float | None = None
        self.delay = MIN_DELAY

    # -- lifecycle ---------------------------------------------------------------

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self.run, name="binance-book-stream", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self.stop_event.set()
        with self._lock:
            ws = self._ws
        if ws is not None:
            self._close(ws)  # unblocks a recv() waiting in the stream thread
        self.book.set_connected(False)

    def join(self, timeout: float = 6.0) -> bool:
        """True when the stream thread has terminated (or never started)."""
        if self._thread is not None:
            self._thread.join(timeout)
            return not self._thread.is_alive()
        return True

    @property
    def alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @staticmethod
    def _close(ws: object) -> None:
        for name in ("shutdown", "close"):
            fn = getattr(ws, name, None)
            if fn is None:
                continue
            try:
                fn()
            except Exception:  # noqa: BLE001 - closing must never raise into the caller
                pass

    # -- loop --------------------------------------------------------------------

    def _session(self, ws) -> None:
        while not self.stop_event.is_set():
            try:
                raw = ws.recv()
            except self._timeout_errors:
                continue  # quiet book: freshness checks expire the cached price
            if not raw:
                break
            if len(raw) > MAX_MESSAGE:
                continue
            try:
                msg = json.loads(raw)
                event = msg.get("data", {})
                if event.get("s") in self.symbols and self.book.ingest(event):
                    self.delay = MIN_DELAY
            except (ValueError, TypeError, AttributeError):
                continue

    def run(self) -> None:
        self.delay = MIN_DELAY
        while not self.stop_event.is_set():
            self.book.set_connected(False)
            pause = None
            ws = None
            try:
                ws = self.connect(self.url, timeout=5)
                with self._lock:
                    self._ws = ws
                if self.stop_event.is_set():
                    break
                self.connects += 1
                self.book.set_connected(True)
                self._session(ws)
            except Exception as exc:  # noqa: BLE001 - a transport failure only ever blocks
                self.last_error = type(exc).__name__
                pause = _retry_after(exc)
            finally:
                self.book.set_connected(False)
                with self._lock:
                    self._ws = None
                if ws is not None:
                    self._close(ws)
                    self.disconnects += 1
            if self.stop_event.is_set():
                break
            wait = self.delay
            if pause is not None:
                wait = pause
                self.paused_until = self._monotonic() + pause
            if self.stop_event.wait(wait):
                break
            self.paused_until = None
            self.delay = min(MAX_DELAY, self.delay * 2)
        self.book.set_connected(False)

    def status(self) -> dict:
        paused = None
        if self.paused_until is not None:
            paused = max(0.0, self.paused_until - self._monotonic())
        return {
            "thread_alive": self.alive,
            "stopping": self.stop_event.is_set(),
            "symbols": sorted(self.symbols),
            "connects": self.connects,
            "disconnects": self.disconnects,
            "next_backoff_seconds": self.delay,
            "rate_limit_pause_remaining_seconds": paused,
            "last_error": self.last_error,
        }
